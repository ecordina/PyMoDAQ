"""The settings of one unit (a spectrometer and the thermostat which controls its temperature)

A *unit* is what the user sets up in the extension: which spectrometer and which thermostat, the integration and
readout times, what is recorded, the ROIs, and the temperature ramp. This module only deals with the parameter tree of
a unit (pyqtgraph ``Parameter``): building it, reading it as plain objects (:class:`~.rois.Roi`,
:class:`~.ramp.RampProgram`...), editing it, and keeping its fields consistent (a ramp is defined by three numbers, the
fourth one is computed and shown read-only). Nothing here talks to a hardware module: see :mod:`.unit`.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator, Optional, Sequence

from pymodaq_gui.parameter import Parameter

from pymodaq_plugins_thermospectro.ramp import (END_AT_FINAL, END_AT_INITIAL, BackMode, BackSpec, Phase, RampMode,
                                                RampProgram, RampSpec, format_duration, make_program)
from pymodaq_plugins_thermospectro import camera, trigger_mode
from pymodaq_plugins_thermospectro.camera import RectRoi, default_rect_rois
from pymodaq_plugins_thermospectro.rois import DEFAULT_AGGREGATION, MODES, Roi, default_rois
from pymodaq_plugins_thermospectro.widgets import CURVE_STYLES, LINES

NONE = 'None'  # nothing selected in a list of modules
SPECTROMETER = 'spectrometer'  # the kinds of unit: a 1D detector...
CAMERA = 'camera'  # ... or a 2D one
ROI_NAME = re.compile(r'^roi\d+$')

#: What a thermal controller does during a run
CONTROL_RAMP = 'Run a ramp'
CONTROL_HOLD = 'Hold at a temperature'
#: What happens when the ramps are over: the controller stays at the initial (bottom) or at the final (top) value and the
#: log goes on until it is stopped, or the log ends (the controller stays at the initial value)
END_INITIAL = 'Stay at the initial value (bottom), go on logging'
END_FINAL = 'Stay at the final value (top), go on logging'
END_LOG = 'End the log'
#: ... and where the program ends in each case (None: the log ends)
END_CHOICES = {END_INITIAL: END_AT_INITIAL, END_FINAL: END_AT_FINAL, END_LOG: None}
#: The fields of a ramp (they are hidden when the controller is held at one temperature)
RAMP_FIELDS = ('mode', 'initial', 'take_current', 'final', 'velocity', 'duration', 'hold_final', 'back_mode',
               'back_velocity', 'back_duration', 'hold_initial', 'n_cycles', 'end_at', 'cycle_duration')

#: The default times of a spectrometer
DEFAULT_INTEGRATION_TIME = 500.0  # ms
DEFAULT_READOUT_TIME = 1.0  # s
DEFAULT_RESTART_AFTER = 2  # readouts missed in a row before the detector is closed and initialized again
DEFAULT_RESTART_ATTEMPTS = 3  # how many times it is closed and initialized again before it is declared lost
#: A detector which is disarmed between the readouts is idle for less than this (s) when the readout time is not much
#: longer than the integration time: arming it again for every readout is then not advised
DISARM_MIN_GAP = 5.0
#: What an instrument measures, until the user says otherwise (the plugins do not say: arbitrary units, A.U.; an ADC gives
#: counts, a power meter W...), and the unit of the integration time
DEFAULT_INTENSITY_UNITS = 'A.U.'
INTEGRATION_UNITS = 'ms'


def roi_definition(key: str, roi: Roi, units: str = 'nm') -> dict:
    """The parameter of a ROI (its edges are in the units of the axis of the spectrum)"""
    return {'title': roi.name, 'name': key, 'type': 'group', 'removable': True, 'children': [
        {'title': 'Name:', 'name': 'name', 'type': 'str', 'value': roi.name},
        {'title': 'From:', 'name': 'start', 'type': 'float', 'value': float(roi.start), 'suffix': units,
         'tip': 'Lower edge of the window. Drag the edges on the spectrum, or type the wavelength here'},
        {'title': 'To:', 'name': 'stop', 'type': 'float', 'value': float(roi.stop), 'suffix': units},
        {'title': 'Value:', 'name': 'aggregation', 'type': 'list', 'limits': list(MODES), 'value': roi.aggregation,
         'tip': 'What this ROI gives at each measurement: one number made of its pixels (mean, sum, median, min, max '
                'or std: the standard deviation), plotted and saved in the csv file with the others, or "crop": the part '
                'of the spectrum in its window, saved with each measurement (a csv file of its own), with nothing to plot'},
        {'title': 'Record:', 'name': 'record', 'type': 'bool', 'value': bool(roi.record),
         'tip': 'Save this ROI at each measurement: its value, or the part of the spectrum if it is a crop'},
        {'title': 'Plot:', 'name': 'plot', 'type': 'bool', 'value': bool(roi.plot),
         'tip': 'Show the value of this ROI in the plot (what is recorded does not change). A crop has no value'},
    ]}


def rect_roi_definition(key: str, roi: RectRoi, units: str = camera.UNITS, n_channels: int = 0) -> dict:
    """The parameter of the ROI of a camera (its edges are in pixels: x along the columns, y along the rows)

    `n_channels` is the number of channels of its images, 0 if it is not known yet: the choice of the channels is only shown
    for several.
    """
    return {'title': roi.name, 'name': key, 'type': 'group', 'removable': True, 'children': [
        {'title': 'Name:', 'name': 'name', 'type': 'str', 'value': roi.name},
        {'title': 'From x:', 'name': 'x0', 'type': 'float', 'value': float(roi.x0), 'suffix': units,
         'tip': 'Left edge of the window. Drag the window on the image, or type the pixel here'},
        {'title': 'To x:', 'name': 'x1', 'type': 'float', 'value': float(roi.x1), 'suffix': units},
        {'title': 'From y:', 'name': 'y0', 'type': 'float', 'value': float(roi.y0), 'suffix': units,
         'tip': 'Top edge of the window (the first row is 0)'},
        {'title': 'To y:', 'name': 'y1', 'type': 'float', 'value': float(roi.y1), 'suffix': units},
        {'title': 'Value:', 'name': 'aggregation', 'type': 'list', 'limits': list(camera.MODES),
         'value': roi.aggregation,
         'tip': 'What this ROI gives at each measurement: one number made of its pixels (mean, sum, median, min, max '
                'or std: the standard deviation), plotted and saved in the csv file with the others, or "crop": its '
                'pixels themselves, saved as images (a tif file of their own), with nothing to plot'},
        {'title': 'Channels:', 'name': 'channels', 'type': 'str', 'value': camera.format_channels(roi.channels),
         'visible': n_channels > 1,
         'tip': 'The channels of the image this ROI is measured on (only for a camera which gives several): "all", or '
                'their numbers counted from 1 (1 = red, 2 = green, 3 = blue), "2, 3" for instance. ' + camera.CHANNELS_RULE},
        {'title': 'Record:', 'name': 'record', 'type': 'bool', 'value': bool(roi.record),
         'tip': 'Save this ROI at each measurement: its value, or its pixels if it is a crop'},
        {'title': 'Plot:', 'name': 'plot', 'type': 'bool', 'value': bool(roi.plot),
         'tip': 'Show the value of this ROI in the plot (what is recorded does not change). A crop has no value'},
    ]}


def unit_definition(number: int, rois: Sequence[Roi], enabled: bool = True, kind: str = SPECTROMETER,
                    thermostat: bool = True, control: str = CONTROL_RAMP) -> dict:
    """The parameter tree of a unit

    Parameters
    ----------
    number: int
        1 or 2: the number of the spectrometer (3: the camera)
    rois: sequence of Roi
        The ROIs it starts with (the :class:`~.camera.RectRoi` of a camera)
    enabled: bool
        Whether the unit is used
    kind: str
        ``spectrometer`` (a 1D detector, the default) or ``camera`` (a 2D one)
    thermostat: bool
        False for an application without thermal controller: what is about the temperature is in the tree (the code
        reads it) but hidden
    control: str
        What the thermal controller does by default: :data:`CONTROL_HOLD` or :data:`CONTROL_RAMP`
    """
    definition = _unit_definition(number, rois, enabled, kind, control)
    if not thermostat:
        _hide_thermostat(definition)
    return definition


#: what is about the thermal controller in the tree of a unit (hidden in the applications which have none)
THERMOSTAT_GROUPS = ('thermostat', 'plot_temperature', 'ramp')
THERMOSTAT_RECORD = ('temperature',)
THERMOSTAT_STATUS = ('phase', 'cycle', 'setpoint', 'temperature')


def _hide_thermostat(definition: dict):
    """No thermal controller in this application: its settings are not shown"""
    for child in definition['children']:
        if child['name'] in THERMOSTAT_GROUPS:
            child['visible'] = False
        elif child['name'] == 'record':
            for leaf in child['children']:
                if leaf['name'] in THERMOSTAT_RECORD:
                    leaf['visible'] = False
                    leaf['value'] = False
        elif child['name'] == 'status':
            for leaf in child['children']:
                if leaf['name'] in THERMOSTAT_STATUS:
                    leaf['visible'] = False


#: What is said of the data which are not divided by the integration time, in the tip of the option which divides the values
SAVED_AS_THEY_COME = {
    SPECTROMETER: 'The full spectra, and the part of the spectrum of the crops, are saved as they come (or divided too: see '
                  'the next box).',
    CAMERA: 'The full images and the crops are saved as they come.'}
#: The option which divides the full spectra (the data of a spectrometer) by the integration time too
SPECTRA_OPTION = {
    SPECTROMETER: [
        {'title': 'Spectra per ms of integration:', 'name': 'spectrum_per_integration', 'type': 'bool', 'value': False,
         'tip': 'Divide the full spectrum, and the part of the spectrum of the ROIs which are a crop, by the integration '
                'time, in ms, of their readout before they are saved: they are then per millisecond (A.U./ms). Off by '
                'default: they are saved as they come, with the integration time next to them. Not while an '
                'experiment runs'}],
    CAMERA: []}


def _unit_definition(number: int, rois: Sequence[Roi], enabled: bool, kind: str, control: str) -> dict:
    cam = kind == CAMERA
    what = 'camera' if cam else 'spectrometer'
    return {'title': 'Camera:' if cam else f'Spectrometer {number}:', 'name': f'unit{number}', 'type': 'group',
            'children': [
        {'title': 'Use it:', 'name': 'enabled', 'type': 'bool', 'value': enabled,
         'tip': f'Untick to leave this {what} (and its thermostat) out of the experiment'},
        {'title': 'Camera:' if cam else 'Spectrometer:', 'name': CAMERA if cam else 'spectrometer',
         'type': 'list', 'limits': [NONE], 'value': NONE,
         'tip': 'The detector module (a 2D detector of the Dashboard) giving the images' if cam
         else 'The detector module (a 1D detector of the Dashboard) giving the spectra'},
        {'title': 'Thermostat:', 'name': 'thermostat', 'type': 'list', 'limits': [NONE], 'value': NONE,
         'tip': f'The actuator module whose position is the temperature of this {what}. It can be the one of '
                f'another unit: only one of them then runs the ramp'},
        {'title': 'Exposure time:' if cam else 'Integration time:', 'name': 'integration_time', 'type': 'float',
         'value': DEFAULT_INTEGRATION_TIME, 'min': 0.0, 'suffix': 'ms',
         'tip': ('Set on the camera when the live view or an experiment starts, and again as soon as it is changed, also '
                 'during an experiment: between two readouts (one on its way is not touched), then the next readout waits '
                 'until the camera has run with the new time (the time of an image of each), so that each image is saved '
                 'with the exposure time it was made with. A time not shorter than the readout time is refused during an '
                 'experiment' if cam else
                 'Set on the spectrometer when the live view starts, and before the next readout when it is changed '
                 'during an experiment')},
        {'title': 'Readout time:', 'name': 'readout_time', 'type': 'float', 'value': DEFAULT_READOUT_TIME,
         'min': 0.05, 'suffix': 's',
         'tip': f'The {what} is read out, and a measurement recorded, once per readout time. '
                f'It must be longer than the {"exposure" if cam else "integration"} time (as many times as the '
                f'module of the {what} averages: its Naverage)'},
        {'title': 'Restart after missed:', 'name': 'restart_after', 'type': 'int', 'value': DEFAULT_RESTART_AFTER,
         'min': 0,
         'tip': f'When a readout gives nothing, the {what} is asked again one {"exposure" if cam else "integration"} time '
                f'later; when this many readouts in a row give nothing, the {what} is closed and initialized again '
                f'(then asked once more one {"exposure" if cam else "integration"} time after, and this many missed '
                f'readouts in a row are needed again to restart it again, see "Restart attempts"). 1: restart at the first '
                f'missed readout. 0: never restarted, and never given up on because of missed readouts (the "Stop if no '
                f'data for" time of the experiment then applies, unless "Never give up" is ticked: it is asked again and '
                f'again). Can be changed during an experiment'},
        {'title': 'Restart attempts:', 'name': 'restart_attempts', 'type': 'int', 'value': DEFAULT_RESTART_ATTEMPTS,
         'min': 0,
         'tip': f'How many times the {what} is closed and initialized again while it gives nothing (the count starts '
                f'again when data come back). When it still gives nothing after the last one (this many missed readouts in '
                f'a row again, see "Restart after missed"), the {what} is declared lost: it is not read out any more. The '
                f'experiment goes on while another spectrometer or camera is read, and stops when all of them are lost '
                f'(a thermostat which fails never stops it). 0: not restarted, lost after the first missed readouts. Can '
                f'be changed during an experiment. See also "Never give up"'},
        {'title': 'Never give up:', 'name': 'keep_trying', 'type': 'bool', 'value': cam,
         'tip': f'Ticked ({"the default for a camera" if cam else "not the default for a spectrometer"}): the {what} is '
                f'never declared lost because it gives nothing. Once the restart attempts are used up it rests a while '
                f'(30 s, 1 min, 2 min, then 5 min each time) and is initialized again, as long as the experiment goes on; '
                f'the readouts of that time are missed ones, and the recording goes on as soon as it gives data again. An '
                f'experiment is never stopped because of missed readouts then. Unticked: it is lost after the attempts, '
                f'and an experiment which has no other {"camera or spectrometer" if cam else "spectrometer or camera"} '
                f'stops. Can be changed during an experiment'},
        {'title': 'Disarm between readouts:', 'name': 'disarm', 'type': 'bool', 'value': False,
         'tip': f'Stop the acquisition of the {what} once a readout has come back, and arm it again for the next one: it '
                f'is not left running (a camera free-running, a spectrometer measuring) in the meantime. The readouts '
                f'are still asked once per readout time, with the {"exposure" if cam else "integration"} time set here: '
                f'the {what} is woken up by each of them. Not advised when the readout time is less than '
                f'{DISARM_MIN_GAP:g} s longer than the {"exposure" if cam else "integration"} time. Can be changed during '
                f'an experiment'},
    ] + (ACQUISITION_LEAVES if cam else []) + [
        {'title': 'Intensity unit:', 'name': 'intensity_units', 'type': 'str', 'value': DEFAULT_INTENSITY_UNITS,
         'tip': f'The unit of what the {what} measures (the instrument does not say): A.U. (arbitrary units) unless '
                'you write another one (counts, V...). It is shown in the plots and saved with the data. What is '
                'divided by the integration time is in this unit per ms (A.U./ms)'},
        {'title': 'Per ms of integration:' if not cam else 'Per ms of exposure:', 'name': 'per_integration',
         'type': 'bool', 'value': False,
         'tip': f'Divide the value of each ROI (the ROIs which give a number) by the '
                f'{"exposure" if cam else "integration"} time, in ms, of its readout: the values (curves and file) are '
                f'then per millisecond, and do not jump when the time is changed during an experiment. The time is '
                f'saved too. {SAVED_AS_THEY_COME[kind]} Not while an experiment runs'},
    ] + SPECTRA_OPTION[kind] + (BAYER_LEAVES if cam else []) + [
        {'title': 'Record to disk:', 'name': 'record', 'type': 'group', 'children': [
            {'title': 'The full image:', 'name': 'image', 'type': 'bool', 'value': False,
             'tip': 'Save the whole image (a lot of data: a camera gives megabytes), every "Full image every" seconds'}
            if cam else
            {'title': 'The full spectrum:', 'name': 'spectrum', 'type': 'bool', 'value': True,
             'tip': 'Save the whole spectrum, every "Full spectrum every" seconds'},
            {'title': 'Full image every:', 'name': 'image_interval', 'type': 'float', 'value': 60.0, 'min': 0.0,
             'suffix': 's', 'tip': 'Only if "The full image" is ticked (it is not by default: an image is megabytes, '
                                   'two days of one every minute are gigabytes). The ROIs and the temperature are '
                                   'saved at each measurement, the whole image only this often (0: at each '
                                   'measurement). A long log of a camera needs it large'}
            if cam else
            {'title': 'Full spectrum every:', 'name': 'spectrum_interval', 'type': 'float', 'value': 0.0, 'min': 0.0,
             'suffix': 's', 'tip': 'The ROIs and the temperature are saved at each measurement, the whole spectrum '
                                   'only this often (0: at each measurement)'},
            {'title': 'The temperature:', 'name': 'temperature', 'type': 'bool', 'value': True,
             'tip': 'Save the measured temperature (and the set-point, the cycle and the phase of the ramp) '
                    'at each measurement'},
            {'title': 'The exposure time:' if cam else 'The integration time:', 'name': 'integration_time',
             'type': 'bool', 'value': True,
             'tip': 'Save the time the instrument integrated for each measurement (in ms): it can be changed while '
                    'an experiment runs'},
            {'title': 'Crops every:', 'name': 'crop_interval', 'type': 'float', 'value': 0.0, 'min': 0.0,
             'suffix': 's', 'tip': ('The pixels of the ROIs which are a crop (see "Value" of a ROI) are saved this often '
                                    '(0: at each measurement). A crop is as large as its rectangle: a long log of a '
                                    'large one needs this large' if cam else
                                    'The part of the spectrum of the ROIs which are a crop (see "Value" of a ROI) is '
                                    'saved this often (0: at each measurement)')},
        ]},
        {'title': 'Plot the temperature:', 'name': 'plot_temperature', 'type': 'bool', 'value': True,
         'tip': 'Show the temperature on the plot of the ROIs, on its own scale (at the right)'},
        {'title': 'Draw the ROIs as:', 'name': 'plot_style', 'type': 'list', 'limits': list(CURVE_STYLES), 'value': LINES,
         'tip': 'How the curves of the plot of the ROIs (and the temperature) are drawn: lines joining the measurements, '
                'a point for each measurement (a hollow one for the set-point), or both. Also in the menu of the plot '
                '(right click). Only the plot: nothing changes in what is saved. Can be changed during an experiment'},
        {'title': 'ROIs:', 'name': 'rois', 'type': 'group', 'expanded': False,
         'tip': 'The same ROIs as in the ROI manager (the tab next to the settings), which is the easier way to set '
                'them up',
         'children': [
             {'title': 'Add a ROI', 'name': 'add_roi', 'type': 'action',
              'tip': f'Or use the ROI manager, or double click on the {"image" if cam else "spectrum"}. Right click '
                     'on a ROI here to remove it'},
             {'title': 'Reset to the default ROIs', 'name': 'reset_rois', 'type': 'action',
              'tip': f'Replace the ROIs by the {"four" if cam else "six"} default ones. The ROIs are remembered for '
                     'the next experiment as soon as they change'},
         ] + [(rect_roi_definition if cam else roi_definition)(f'roi{index:02d}', roi)
              for index, roi in enumerate(rois)]},
        {'title': 'Thermal controller:', 'name': 'ramp', 'type': 'group', 'children': [
            {'title': 'Drive it:', 'name': 'run', 'type': 'bool', 'value': True,
             'tip': 'Untick to only record this unit (the temperature of its thermostat), without driving the thermostat'},
            {'title': 'Mode:', 'name': 'control', 'type': 'list', 'limits': [CONTROL_HOLD, CONTROL_RAMP],
             'value': control,
             'tip': 'Hold the thermal controller at one temperature, or run a temperature ramp'},
            {'title': 'Temperature:', 'name': 'hold_temperature', 'type': 'float', 'value': 25.0,
             'tip': 'The temperature the thermal controller is set to when the log starts, and held at until it stops'},
            {'title': 'Defined by:', 'name': 'mode', 'type': 'list', 'limits': [mode.value for mode in RampMode],
             'value': RampMode.VELOCITY.value,
             'tip': 'Three of the four numbers define the ramp, the fourth one is computed (and read-only)'},
            {'title': 'Initial value:', 'name': 'initial', 'type': 'float', 'value': 25.0,
             'tip': 'The value the cycles start from and come back to'},
            {'title': 'Use the current one', 'name': 'take_current', 'type': 'action',
             'tip': 'Take the temperature the thermostat has now as the initial value'},
            {'title': 'Final value:', 'name': 'final', 'type': 'float', 'value': 35.0,
             'tip': 'The value reached at the end of the ramp (above or below the initial one)'},
            {'title': 'Velocity:', 'name': 'velocity', 'type': 'float', 'value': 2.0, 'suffix': '/min',
             'tip': 'Speed of the ramp. Negative to cool down when the final value is not given'},
            {'title': 'Duration:', 'name': 'duration', 'type': 'float', 'value': 5.0, 'min': 0.0, 'suffix': 'min',
             'tip': 'Time to go from the initial to the final value'},
            {'title': 'Wait at the final value:', 'name': 'hold_final', 'type': 'float', 'value': 0.0, 'min': 0.0,
             'suffix': 'min'},
            {'title': 'Way back defined by:', 'name': 'back_mode', 'type': 'list',
             'limits': [mode.value for mode in BackMode], 'value': BackMode.SAME.value,
             'tip': 'How the temperature goes back to the initial value after the wait'},
            {'title': 'Way back velocity:', 'name': 'back_velocity', 'type': 'float', 'value': 2.0, 'min': 0.0,
             'suffix': '/min'},
            {'title': 'Way back duration:', 'name': 'back_duration', 'type': 'float', 'value': 5.0, 'min': 0.0,
             'suffix': 'min'},
            {'title': 'Wait at the initial value:', 'name': 'hold_initial', 'type': 'float', 'value': 0.0,
             'min': 0.0, 'suffix': 'min'},
            {'title': 'Number of cycles:', 'name': 'n_cycles', 'type': 'int', 'value': 1, 'min': 0,
             'tip': 'How many times the cycle (ramp, wait, way back, wait) is run. 0: until "End at the top" or '
                    '"End at the bottom" (toolbar) or Stop is pressed'},
            {'title': 'When the ramps are over:', 'name': 'end_at', 'type': 'list',
             'limits': [END_INITIAL, END_FINAL, END_LOG], 'value': END_INITIAL,
             'tip': 'After the last cycle the controller stays at the initial value (the bottom: the end of the last way '
                    'back) or at the final value (the top: the last cycle stops when it is reached, with no way back) '
                    'and the log goes on, with the controller held there, until you press Stop (or the duration of '
                    'the log is over). "End the log": the log ends with the ramps. "End at the top" and "End at the '
                    'bottom" in the toolbar do the same at any time, Stop brings the ramps back to the initial value '
                    'and ends the log'},
            {'title': 'One cycle lasts:', 'name': 'cycle_duration', 'type': 'str', 'value': '', 'readonly': True},
        ]},
        {'title': 'Status:', 'name': 'status', 'type': 'group', 'children': [
            {'title': 'Phase:', 'name': 'phase', 'type': 'str', 'value': Phase.IDLE.value, 'readonly': True},
            {'title': 'Cycle:', 'name': 'cycle', 'type': 'int', 'value': 0, 'readonly': True},
            {'title': 'Set-point:', 'name': 'setpoint', 'type': 'float', 'value': 0.0, 'readonly': True},
            {'title': 'Temperature:', 'name': 'temperature', 'type': 'float', 'value': 0.0, 'readonly': True},
            {'title': 'Measurements:', 'name': 'measurements', 'type': 'int', 'value': 0, 'readonly': True},
            {'title': 'Missed readouts:', 'name': 'missed', 'type': 'int', 'value': 0, 'readonly': True,
             'tip': 'The readouts which gave nothing since the live view or the experiment began: the ones which were '
                    'not made because the previous one had not come back, and the ones which were given up'},
            {'title': 'Restarts:', 'name': 'restarts', 'type': 'int', 'value': 0, 'readonly': True,
             'tip': 'How many times the camera was closed and initialized again because its images did not come'},
        ]},
    ]}


def leaves(param: Parameter) -> Iterator[Parameter]:
    """The parameters of a tree which have no child"""
    for child in param.children():
        if child.hasChildren():
            yield from leaves(child)
        else:
            yield child


class UnitSettings:
    """Reads and edits the parameter tree of a unit

    Parameters
    ----------
    param: Parameter
        The group of the unit, as built by :func:`unit_definition`
    number: int
        The number of the spectrometer (1, 2)
    """

    #: The kind of unit, the name of the setting holding the detector module, and the one of the box saving the data
    KIND = SPECTROMETER
    DETECTOR = 'spectrometer'
    FULL_DATA = 'spectrum'
    #: The fields of a ROI which are its edges
    EDGES = ('start', 'stop')

    def __init__(self, param: Parameter, number: int):
        self.param = param
        self.number = number
        self.axis_units = 'nm'  # what the edges of the ROIs are in: the units of the axis of the spectrum
        self._busy = 0
        self._known_rois: dict[str, Parameter] = {}
        self.refresh_known_rois()
        self.refresh_ramp()

    # ----------------------------------------------------------------------------------------------------------
    # what is selected
    # ----------------------------------------------------------------------------------------------------------
    def __getitem__(self, path) -> object:
        return self.param[path]

    def child(self, *names: str) -> Parameter:
        return self.param.child(*names)

    @property
    def enabled(self) -> bool:
        return bool(self.param['enabled'])

    @property
    def spectrometer(self) -> str:
        """The name of the detector module (the camera of a camera unit)"""
        return self.param[self.DETECTOR]

    @property
    def thermostat(self) -> str:
        return self.param['thermostat']

    @property
    def integration_time(self) -> float:
        """ms"""
        return float(self.param['integration_time'])

    @property
    def readout_time(self) -> float:
        """s, never less than the minimum of the parameter (a setting loaded from a file does not keep it)"""
        return max(0.05, float(self.param['readout_time']))

    @property
    def restart_after(self) -> int:
        """How many readouts in a row may be missed before the detector is initialized again (0: never)"""
        leaf = self.param.names.get('restart_after')  # (a tree saved by an older version has none)
        return max(0, int(leaf.value())) if leaf is not None else DEFAULT_RESTART_AFTER

    @property
    def disarm(self) -> bool:
        """The detector is stopped between the readouts (and armed again by the next one)"""
        leaf = self.param.names.get('disarm')  # (a tree saved by an older version has none)
        return bool(leaf.value()) if leaf is not None else False

    @property
    def restart_attempts(self) -> int:
        """How many times the detector is initialized again while it gives nothing, before it is declared lost"""
        leaf = self.param.names.get('restart_attempts')  # (a tree saved by an older version has none)
        return max(0, int(leaf.value())) if leaf is not None else DEFAULT_RESTART_ATTEMPTS

    @property
    def keep_trying(self) -> bool:
        """The detector is never declared lost because it gives nothing: it rests and is initialized again (a tree saved
        by an older version has no such leaf: a camera never gives up, a spectrometer does, as before)"""
        leaf = self.param.names.get('keep_trying')
        return bool(leaf.value()) if leaf is not None else getattr(self, 'KIND', '') == CAMERA

    @property
    def record_spectrum(self) -> bool:
        """The full spectrum (the full image of a camera) is saved"""
        return bool(self.param['record', self.FULL_DATA])

    @property
    def record_temperature(self) -> bool:
        return bool(self.param['record', 'temperature'])

    @property
    def record_integration(self) -> bool:
        """The integration (exposure) time of each measurement is saved"""
        try:
            return bool(self.param['record', 'integration_time'])
        except KeyError:  # (settings loaded from a file made before it existed)
            return True

    @property
    def intensity_units(self) -> str:
        """What the detector measures (A.U., arbitrary units, unless the user says otherwise)"""
        try:
            return str(self.param['intensity_units']).strip()
        except KeyError:
            return DEFAULT_INTENSITY_UNITS

    @property
    def per_integration(self) -> bool:
        """The values of the ROIs are divided by the integration time of their readout"""
        try:
            return bool(self.param['per_integration'])
        except KeyError:
            return False

    @property
    def value_units(self) -> str:
        """The units of the values of the ROIs: the intensity unit, per ms of integration if they are divided by it"""
        units = self.intensity_units
        if not self.per_integration:
            return units
        return f'{units}/{INTEGRATION_UNITS}' if units else f'1/{INTEGRATION_UNITS}'

    @property
    def plot_temperature(self) -> bool:
        return bool(self.param['plot_temperature'])

    @property
    def plot_style(self) -> str:
        """How the curves of the ROIs are drawn, one of CURVE_STYLES (lines in a tree saved by an older version)"""
        leaf = self.param.names.get('plot_style')
        return leaf.value() if leaf is not None and leaf.value() in CURVE_STYLES else LINES

    @property
    def run_ramp(self) -> bool:
        """The unit drives its thermostat (it holds it at a temperature or runs a ramp), else it only records"""
        return bool(self.param['ramp', 'run'])

    @property
    def control(self) -> str:
        """What the thermal controller does: :data:`CONTROL_HOLD` or :data:`CONTROL_RAMP`"""
        return str(self.param['ramp', 'control'])

    @property
    def holds(self) -> bool:
        """The thermal controller is held at one temperature (and not run through a ramp)"""
        return self.control == CONTROL_HOLD

    @property
    def hold_temperature(self) -> float:
        return float(self.param['ramp', 'hold_temperature'])

    @property
    def end_at(self) -> str:
        """What happens when the ramps are over: :data:`END_INITIAL`, :data:`END_FINAL` or :data:`END_LOG`"""
        return str(self.param['ramp', 'end_at'])

    @property
    def after_program(self) -> Optional[str]:
        """Where the ramps end and the log goes on (``'initial'`` or ``'final'``), None if the log ends with them"""
        return END_CHOICES.get(self.end_at, END_AT_INITIAL)

    @property
    def full_interval(self) -> float:
        """s, how often the whole spectrum (image) is saved: 0 for each measurement"""
        return max(0.0, float(self.param['record', 'image_interval' if self.KIND == CAMERA else 'spectrum_interval']))

    @property
    def crop_interval(self) -> float:
        """s, how often the pixels of the ROIs which are a crop are saved: 0 for each measurement"""
        try:
            return max(0.0, float(self.param['record', 'crop_interval']))
        except KeyError:  # (settings loaded from a file made before it existed)
            return 0.0

    @property
    def spectrum_per_integration(self) -> bool:
        """The full spectra (and the part of the spectrum of the crops) are divided by the integration time before they
        are saved (a camera has none)"""
        try:
            return bool(self.param['spectrum_per_integration'])
        except KeyError:
            return False

    @property
    def spectrum_units(self) -> str:
        """The units of the full spectra (of the full images of a camera), and of the crops: the intensity unit, per ms of
        integration if they are divided by it"""
        units = self.intensity_units
        if not self.spectrum_per_integration:
            return units
        return f'{units}/{INTEGRATION_UNITS}' if units else f'1/{INTEGRATION_UNITS}'

    def set_modules(self, spectrometers: Sequence[str], thermostats: Sequence[str],
                    spectrometer: Optional[str] = None, thermostat: Optional[str] = None):
        """Offer the modules of the Dashboard, keeping the selection (or selecting the given ones) if it still exists

        The caller attaches the unit to the modules: what happens in the lists on the way (a list which has just got
        new limits has no value for a moment) is not to be followed.
        """
        with self.busy():
            for leaf, names, wanted in ((self.DETECTOR, spectrometers, spectrometer),
                                        ('thermostat', thermostats, thermostat)):
                param = self.param.child(leaf)
                current = param.value()
                limits = [NONE] + list(names)
                param.setLimits(limits)
                if wanted is not None and wanted in limits:
                    param.setValue(wanted)
                elif current in limits:
                    param.setValue(current)
                else:
                    param.setValue(NONE)

    # ----------------------------------------------------------------------------------------------------------
    # ROIs
    # ----------------------------------------------------------------------------------------------------------
    @property
    def roi_keys(self) -> list[str]:
        """The names of the parameters of the ROIs, in the order they are numbered, plotted and saved"""
        return [child.name() for child in self.param.child('rois').children() if ROI_NAME.match(child.name())]

    def roi(self, key: str) -> Roi:
        group = self.param.child('rois', key)
        start, stop = sorted((float(group['start']), float(group['stop'])))
        aggregation = str(group['aggregation']) if 'aggregation' in group.names else DEFAULT_AGGREGATION
        return Roi(str(group['name']), start, stop, bool(group['record']), bool(group['plot']),
                   aggregation if aggregation in MODES else DEFAULT_AGGREGATION)

    @property
    def rois(self) -> list[Roi]:
        return [self.roi(key) for key in self.roi_keys]

    def refresh_known_rois(self):
        """Remember the parameters of the ROIs, to recognize one which was removed (it has no parent any more)"""
        self._known_rois = {key: self.param.child('rois', key) for key in self.roi_keys}

    def owned_removed(self, param: Parameter) -> bool:
        """Whether a parameter which was just removed from the tree was a ROI of this unit"""
        return any(param is known for known in self._known_rois.values()) and param.parent() is None

    def add_roi(self, roi: Roi) -> str:
        """Add a ROI at the end of the list, returns the name of its parameter"""
        numbers = [int(key[3:]) for key in self.roi_keys] + [int(key[3:]) for key in self._known_rois]
        key = f'roi{(max(numbers) + 1 if numbers else 0):02d}'
        with self.busy():
            self.param.child('rois').addChild(self.roi_definition(key, roi))
        self.refresh_known_rois()
        return key

    def roi_definition(self, key: str, roi) -> dict:
        """The parameter of a ROI"""
        return roi_definition(key, roi, self.axis_units)

    def set_axis_units(self, units: str):
        """Show the units of the wavelengths of the spectrum as the ones of the edges of the ROIs"""
        self.axis_units = units
        with self.busy():
            for key in self.roi_keys:
                for edge in self.EDGES:
                    self.param.child('rois', key, edge).setOpts(suffix=units)

    def remove_roi(self, key: str):
        with self.busy():
            self.param.child('rois', key).remove()
        self.refresh_known_rois()

    def set_rois(self, rois: Sequence[Roi]):
        """Replace all the ROIs"""
        with self.busy():
            for key in self.roi_keys:
                self.param.child('rois', key).remove()
            self._known_rois = {}
            for roi in rois:
                self.add_roi(roi)
        self.refresh_known_rois()

    def set_roi_edges(self, key: str, start: float, stop: float):
        with self.busy():
            group = self.param.child('rois', key)
            group.child('start').setValue(float(start))
            group.child('stop').setValue(float(stop))

    def new_roi(self, center: float, width: Optional[float] = None) -> Roi:
        """A ROI around a wavelength: as wide as the last one by default"""
        if width is None:
            existing = self.rois
            width = existing[-1].width if existing else 5.0
            width = width if width > 0 else 5.0
        number = len(self.roi_keys) + 1
        names = {roi.name for roi in self.rois}
        while f'ROI {number}' in names:
            number += 1
        return Roi(f'ROI {number}', round(center - width / 2., 3), round(center + width / 2., 3))

    def default_rois(self) -> list[Roi]:
        return default_rois(self.number)

    def update_roi_title(self, key: str):
        """The group of a ROI is called as the ROI"""
        group = self.param.child('rois', key)
        if group.title() != group['name']:
            group.setOpts(title=str(group['name']))

    # ----------------------------------------------------------------------------------------------------------
    # the ramp
    # ----------------------------------------------------------------------------------------------------------
    @contextmanager
    def busy(self):
        """While the program itself changes the tree: :meth:`classify` ignores what happens"""
        self._busy += 1
        try:
            yield
        finally:
            self._busy -= 1

    @property
    def is_busy(self) -> bool:
        return self._busy > 0

    def ramp_spec(self) -> RampSpec:
        ramp = self.param.child('ramp')
        return RampSpec(RampMode(ramp['mode']), float(ramp['initial']), float(ramp['final']), float(ramp['velocity']),
                        float(ramp['duration']))

    def back_spec(self) -> BackSpec:
        ramp = self.param.child('ramp')
        return BackSpec(BackMode(ramp['back_mode']), float(ramp['back_velocity']), float(ramp['back_duration']))

    def program(self) -> RampProgram:
        """The temperature program as set

        Raises
        ------
        ValueError
            if it is not defined (the message says why)
        """
        ramp = self.param.child('ramp')
        return make_program(self.ramp_spec(), self.back_spec(), hold_final=float(ramp['hold_final']),
                            hold_initial=float(ramp['hold_initial']), n_cycles=int(ramp['n_cycles']),
                            end_at=self.after_program or END_AT_INITIAL)

    def refresh_ramp(self):
        """Keep the fields of the ramp consistent

        The three numbers which define the ramp (or the way back) are editable, the fourth one is computed from them
        and read-only. A text tells how long a cycle lasts, or what is wrong.
        """
        ramp = self.param.child('ramp')
        mode = RampMode(ramp['mode'])
        back_mode = BackMode(ramp['back_mode'])
        given = {RampMode.VELOCITY: ('final', 'velocity'), RampMode.DURATION: ('final', 'duration'),
                 RampMode.FINAL: ('velocity', 'duration')}[mode]
        back_given = {BackMode.SAME: (), BackMode.VELOCITY: ('back_velocity',),
                      BackMode.DURATION: ('back_duration',)}[back_mode]
        with self.busy():
            for name in ('final', 'velocity', 'duration'):
                ramp.child(name).setOpts(readonly=name not in given)
            for name in ('back_velocity', 'back_duration'):
                ramp.child(name).setOpts(readonly=name not in back_given)
            spec = self.ramp_spec()
            solved = None
            if not spec.problems():
                solved = spec.solve()
                for name in ('final', 'velocity', 'duration'):
                    if name not in given:
                        ramp.child(name).setValue(float(getattr(solved, name)))
                span = abs(solved.final - solved.initial)
                rate = abs(solved.velocity)
                back = self.back_spec()
                if not back.problems():
                    computed = back.rate(span, rate)
                    if back_mode != BackMode.VELOCITY:
                        ramp.child('back_velocity').setValue(float(computed))
                    if back_mode != BackMode.DURATION:
                        ramp.child('back_duration').setValue(float(span / computed))
            ramp.child('cycle_duration').setValue(self.describe_program())
            ramp.child('cycle_duration').setOpts(tip=self.describe_program(full=True))
            self._show_fields()

    def hide_unused(self, thermostat: bool = True):
        """Hide again what is not used: the search box of the settings shows every parameter when it is emptied

        Parameters
        ----------
        thermostat: bool
            False for an application without thermal controller (all that is about it is hidden), True: only the
            fields of the ramp or of the hold which do not apply are hidden
        """
        with self.busy():
            if thermostat:
                self._show_fields()
                return
            for name in THERMOSTAT_GROUPS:
                self.param.child(name).setOpts(visible=False)
            for group, names in (('record', THERMOSTAT_RECORD), ('status', THERMOSTAT_STATUS)):
                for name in names:
                    self.param.child(group, name).setOpts(visible=False)

    def _show_fields(self):
        """A unit which does not drive its thermostat shows nothing of it; one which holds a temperature shows that
        temperature, one which runs a ramp shows the ramp"""
        ramp = self.param.child('ramp')
        drives, holds = bool(ramp['run']), self.holds
        ramp.child('control').setOpts(visible=drives)
        ramp.child('hold_temperature').setOpts(visible=drives and holds)
        for name in RAMP_FIELDS:
            ramp.child(name).setOpts(visible=drives and not holds)

    def describe_program(self, full: bool = False) -> str:
        """How long a cycle lasts (and all the cycles), or why the program is not valid

        The short text is what the tree shows (its column is narrow): what the setting *When the ramps are over* says is
        only repeated when it is not the usual thing. `full` tells everything (the tooltip of the line).
        """
        try:
            program = self.program()
        except ValueError as e:
            return f'invalid: {e}'
        text = (f'{format_duration(program.cycle_duration)} (ramp {format_duration(program.duration_out)}, '
                f'way back {format_duration(program.duration_back)})')
        after = self.after_program
        if program.total_duration is None:
            return text + (', repeated until you end the ramps or press Stop' if full else ', until stopped')
        text += f', {program.n_cycles} cycles: {format_duration(program.total_duration)}'
        if after == END_AT_FINAL:
            text += ' (ends at the top)'
        if full:
            text += {None: ', then the log ends',
                     END_AT_INITIAL: ', then the log goes on at the initial value until you press Stop',
                     END_AT_FINAL: ', then the log goes on at the final value until you press Stop'}[after]
        elif after is None:
            text += ', then the log ends'
        return text

    def set_units(self, units: str):
        """Show the units of the thermostat in the fields of the ramp and of the status"""
        suffix = f' {units}' if units else ''
        with self.busy():
            for name in ('initial', 'final', 'hold_temperature'):
                self.param.child('ramp', name).setOpts(suffix=units)
            for name in ('velocity', 'back_velocity'):
                self.param.child('ramp', name).setOpts(suffix=f'{units}/min' if units else '/min')
            for name in ('setpoint', 'temperature'):
                self.param.child('status', name).setOpts(suffix=units)
        return suffix

    # ----------------------------------------------------------------------------------------------------------
    # what changed
    # ----------------------------------------------------------------------------------------------------------
    def classify(self, param: Parameter) -> Optional[tuple[str, Optional[str]]]:
        """What kind of setting of this unit a parameter is, to know what to update when it changes

        Returns
        -------
        (kind, key) or None
            None if the parameter is not one of this unit, or the program is changing it itself. The kinds are
            ``enabled``, ``modules``, ``integration``, ``readout``, ``disarm``, ``acquisition``, ``units`` (key: the intensity unit or the division by
            the integration time), ``record``, ``plot_temperature``, ``plot_style``, ``ramp`` (key: the name of the field) and, for the ROIs (key: the name of the ROI) ``roi_edges``, ``roi_name``, ``roi_record``,
            ``roi_plot``, ``roi_aggregation``, ``roi_channels``
        """
        if self.is_busy:
            return None
        try:
            path = self.param.childPath(param)
        except Exception:
            return None
        if not path:
            return None
        if path[0] == 'rois' and len(path) == 3 and ROI_NAME.match(path[1]):
            kind = {**{edge: 'roi_edges' for edge in self.EDGES}, 'name': 'roi_name', 'record': 'roi_record',
                    'plot': 'roi_plot', 'aggregation': 'roi_aggregation', 'channels': 'roi_channels'}.get(path[2])
            return (kind, path[1]) if kind else None
        head = path[0]
        if head in ('enabled', 'plot_temperature', 'plot_style'):
            return head, None
        if head in (self.DETECTOR, 'thermostat'):
            return 'modules', head
        if head == 'integration_time':
            return 'integration', None
        if head in ('intensity_units', 'per_integration', 'spectrum_per_integration'):
            return 'units', head
        if head == 'readout_time':
            return 'readout', None
        if head == 'disarm':
            return 'disarm', None
        if head == 'acquisition':
            return 'acquisition', None
        if head == 'record':
            return 'record', path[-1]
        if head == 'ramp' and len(path) == 2:
            return 'ramp', path[1]
        return None

    # ----------------------------------------------------------------------------------------------------------
    # during an experiment
    # ----------------------------------------------------------------------------------------------------------
    def lock(self, locked: bool):
        """Forbid what would change an experiment which is running

        A group does not disable its children in the tree: every leaf is disabled. The plot buttons and the
        integration time stay usable.
        """
        with self.busy():
            for leaf in leaves(self.param):
                path = tuple(self.param.childPath(leaf))
                if leaf.opts.get('readonly') or path[0] == 'status':
                    continue
                roi_plot = len(path) == 3 and path[0] == 'rois' and path[2] == 'plot'
                if path in (('plot_temperature',), ('plot_style',)) or roi_plot:
                    continue  # what is plotted, and how, can be changed during the experiment
                if path == ('integration_time',):
                    continue  # so can the integration time: it is saved with each measurement
                if path in (('restart_after',), ('restart_attempts',), ('keep_trying',), ('disarm',), ('acquisition',)):
                    continue  # and when to restart the detector, how many times, whether it is disarmed, how a camera is read
                leaf.setOpts(enabled=not locked)
            for key in self.roi_keys:
                self.param.child('rois', key).setOpts(removable=not locked)


ACQUISITION_LEAVES = [
    {'title': 'Acquisition:', 'name': 'acquisition', 'type': 'list',
     'limits': [trigger_mode.ACQ_TRIGGER, trigger_mode.ACQ_NEWEST, trigger_mode.ACQ_CONTINUOUS],
     'value': trigger_mode.ACQ_TRIGGER, 'visible': False,
     'tip': f'Only for a camera of the plugin Thorlabs_TSI_Trigger (the default one of the Thorlabs scientific cameras): how '
            f'it is read. One frame per trigger: the camera is idle between the readouts and each readout triggers one '
            f'exposure (nothing is made, nor lost, in between): for readouts far apart; a readout time less than '
            f'{trigger_mode.TRIGGER_MIN_GAP:g} s longer than the exposure time is too short for it (a warning says so). '
            f'Continuous, newest image: the camera runs, the last 5 images are kept and a readout takes the newest one at '
            f'once: for readouts a few seconds apart. Continuous, next image: the camera runs and a readout waits for the '
            f'next image (what the plugin Thorlabs_TSI does). It is set on the module of the camera. Can be changed during '
            f'an experiment'},
]

RGB_CHOICE = 'RGB (raw counts, interpolated)'
BAYER_CHOICE = 'Bayer (1 channel mosaic)'
BAYER_LEAVES = [
    {'title': 'Show the Bayer image as:', 'name': 'bayer_display', 'type': 'list', 'limits': [RGB_CHOICE, BAYER_CHOICE],
     'value': RGB_CHOICE, 'visible': False,
     'tip': 'Only for a color camera. Its values are always the raw counts of the sensor (no white balance, no color matrix, '
            'nothing clipped). The mosaic has one channel; the RGB image fills the missing colors of each pixel by bilinear '
            'interpolation (see "Interpolate the colors"), and the measured pixels keep their count. The ROIs are measured on '
            'what is shown'},
    {'title': 'Record the Bayer image as:', 'name': 'bayer_record', 'type': 'list', 'limits': [RGB_CHOICE, BAYER_CHOICE],
     'value': BAYER_CHOICE, 'visible': False,
     'tip': 'Only for a color camera: what the full images and the crops of the file are, whatever is shown. The mosaic is '
            'exactly what the sensor measured (1 channel); the RGB image is interpolated from it (3 channels, float)'},
    {'title': 'Interpolate the colors:', 'name': 'bayer_interpolate', 'type': 'bool', 'value': True, 'visible': False,
     'tip': 'Only for a color camera, and for the RGB images (shown or recorded). Ticked: BILINEAR interpolation. Each '
            'pixel of the sensor measured one color behind its filter (red, green or blue); each of the 2 others is the plain '
            'mean of the pixels of that color among its 8 neighbours: for a red or a blue pixel, the green is the mean of its '
            '4 neighbours above, below, left and right, and the other color the mean of its 4 diagonal neighbours; for a green '
            'pixel, the red and the blue are the mean of its 2 neighbours of that color. The pixels which measured a color '
            'keep their count. Nothing else is done: no edge detection, no white balance, no color matrix, nothing '
            'clipped (the borders of the image have fewer neighbours). Unticked: nothing is interpolated, each channel only '
            'holds the pixels which measured that color (a red one for each 4 pixels, a green one for each 2, a blue one for '
            'each 4) and is nan (empty) elsewhere; the ROIs are measured on the pixels which are there. What was done is '
            'written in the file (camera_info). Not while an experiment runs'},
]


class CameraSettings(UnitSettings):
    """The settings of a unit whose detector is a camera: the ROIs are rectangles of the image (in pixels)

    The unit works as the one of a spectrometer in every other respect: the exposure time takes the place of the
    integration time, and the full image the one of the full spectrum.
    """
    KIND = CAMERA
    DETECTOR = 'camera'
    FULL_DATA = 'image'
    EDGES = ('x0', 'x1', 'y0', 'y1')

    def __init__(self, param: Parameter, number: int):
        super().__init__(param, number)
        self.axis_units = camera.UNITS
        #: How many channels the images have (0 until the first one comes)
        self.n_channels = 0

    def roi(self, key: str) -> RectRoi:
        group = self.param.child('rois', key)
        x0, x1 = sorted((float(group['x0']), float(group['x1'])))
        y0, y1 = sorted((float(group['y0']), float(group['y1'])))
        aggregation = str(group['aggregation']) if 'aggregation' in group.names else camera.DEFAULT_AGGREGATION
        channels = camera.parse_channels(group['channels']) if 'channels' in group.names else None
        if self.n_channels > 0:  # (until the first image comes what was asked for is kept: it is remembered)
            channels = camera.fit_channels(channels, self.n_channels)
        return RectRoi(str(group['name']), x0, x1, y0, y1, bool(group['record']), bool(group['plot']),
                       aggregation if aggregation in camera.MODES else camera.DEFAULT_AGGREGATION, channels)

    def roi_definition(self, key: str, roi) -> dict:
        return rect_roi_definition(key, roi, self.axis_units, self.n_channels)

    @property
    def bayer_display_rgb(self) -> bool:
        """A color camera is shown (and its ROIs are measured) as red, green and blue interpolated from the mosaic"""
        leaf = self.param.names.get('bayer_display')
        return leaf is None or leaf.value() == RGB_CHOICE

    @property
    def bayer_record_rgb(self) -> bool:
        """The images of a color camera are recorded as red, green and blue interpolated from the mosaic (not as the mosaic)"""
        leaf = self.param.names.get('bayer_record')
        return leaf is not None and leaf.value() == RGB_CHOICE

    @property
    def bayer_interpolate(self) -> bool:
        """The missing colors of the RGB images of a color camera are interpolated (the default)"""
        leaf = self.param.names.get('bayer_interpolate')  # (a tree saved by an older version has none)
        return leaf is None or bool(leaf.value())

    @property
    def acquisition(self) -> str:
        """How the camera is read (the setting *Acquisition* of the plugin Thorlabs_TSI_Trigger): ``ACQ_TRIGGER``
        (the default), ``ACQ_NEWEST`` or ``ACQ_CONTINUOUS`` of :mod:`.trigger_mode`"""
        leaf = self.param.names.get('acquisition')  # (a tree saved by an older version has none)
        return str(leaf.value()) if leaf is not None else trigger_mode.ACQ_TRIGGER

    def set_acquisition_available(self, available: bool):
        """The plugin of the camera has the setting *Acquisition*: the choice of the mode is offered"""
        if 'acquisition' in self.param.names:
            self.param.child('acquisition').setOpts(visible=bool(available))

    def set_bayer(self, available: bool):
        """The camera gives the raw mosaic of a color sensor: the choice of what is shown and recorded is offered"""
        for name in ('bayer_display', 'bayer_record', 'bayer_interpolate'):
            if name in self.param.names:
                self.param.child(name).setOpts(visible=bool(available))

    def set_channel_count(self, n: int) -> bool:
        """The images of the camera have `n` channels

        The choice of the channels of the ROIs is shown if there are several, and a ROI which asked for channels the images do
        not have is measured on all of them (and says so).

        Returns
        -------
        bool
            True if the choice of a ROI changed
        """
        self.n_channels = max(1, int(n))
        changed = False
        with self.busy():
            for key in self.roi_keys:
                group = self.param.child('rois', key)
                if 'channels' not in group.names:  # (settings loaded from a file made before it existed)
                    continue
                leaf = group.child('channels')
                leaf.setOpts(visible=self.n_channels > 1)
                text = camera.format_channels(camera.fit_channels(camera.parse_channels(leaf.value()), self.n_channels))
                if text != leaf.value():
                    leaf.setValue(text)
                    changed = True
        return changed

    def set_roi_edges(self, key: str, x0: float, x1: float, y0: float, y1: float):
        with self.busy():
            group = self.param.child('rois', key)
            for name, value in zip(self.EDGES, (x0, x1, y0, y1)):
                group.child(name).setValue(float(value))

    def new_roi(self, x: float, y: float, side: Optional[float] = None) -> RectRoi:
        """A square ROI around a point of the image: as large as the last one by default"""
        if side is None:
            existing = self.rois
            side = max(existing[-1].width, existing[-1].height) if existing else 100.0
            side = side if side > 0 else 100.0
        number = len(self.roi_keys) + 1
        names = {roi.name for roi in self.rois}
        while f'ROI {number}' in names:
            number += 1
        return RectRoi(f'ROI {number}', round(x - side / 2.), round(x + side / 2.), round(y - side / 2.),
                       round(y + side / 2.))

    def default_rois(self) -> list[RectRoi]:
        return default_rect_rois(self.number)

    def fit_default_rois(self, shape: tuple[int, int]) -> bool:
        """The first image came: if the ROIs are still the default ones, made for a nominal image, fit them to its
        size. Returns True if they were changed"""
        if tuple(shape) == camera.NOMINAL_SHAPE or self.rois != default_rect_rois(self.number):
            return False
        self.set_rois(camera.fit_to_image(self.rois, shape))
        return True
