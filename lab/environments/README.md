# The environments of the lab computers

`pc1-pip.txt` and `pc2-pip.txt` list the Python packages of the two Windows computers (Python 3.12 environments, taken from
their `site-packages` on 2026-10-12). They are references: to make the environment of a computer again, or to see what
differed between them. PyMoDAQ is no longer one of the differences: `install_lab.py` replaces the PyMoDAQ of these lists by
the one of this repository (`5.3.8+lab`) on both computers.

| | PC 1 | PC 2 |
|---|---|---|
| `pymodaq` (in the lists) | 5.3.1 | 5.3.4 |
| `pymodaq_utils` (in the lists) | 5.3.3 | 5.3.4 |
| PyMoDAQ (its five packages) after `install_lab.py` | 5.3.8+lab | 5.3.8+lab |
| Qt | PyQt6 | PyQt6 and PyQt5 (PyMoDAQ takes PyQt6 first: PyQt5 is not used) |
| libusb for pyseabreeze | `libusb-package` + a `libusb_fix.pth` file | `libusb-package` |

The lab plugins are **not** in the lists: they are installed from this repository (`python lab/install_lab.py`), which is
how a computer gets its updates (`git pull`, then the same command if a dependency changed).

The camera packages of these lists (`pymodaq_plugins_thorlabs` 5.0.6, `pymodaq_plugins_utils` 5.3.0, `pylablib` 1.4.5) are the
versions `install_lab.py --camera` installs (they are pinned in it, and a test checks they are the ones of both lists): the plugin
`Thorlabs_TSI_Trigger` of the repository extends the camera base of `pymodaq_plugins_utils` 5.3.0. Later releases moved that base
(5.3.1) and need PyMoDAQ 5.3.9 (5.3.2 and later); unpinned, pip would install them and replace PyMoDAQ by a later release from PyPI.
The same command keeps PyMoDAQ below 5.3.9, so that pip leaves the PyMoDAQ of the repository in place (`pymodaq_plugins_utils`
5.3.0 needs 5.3.2 or later: `5.3.8+lab` is). Change the pins, the lists and the plugin together.

PyMoDAQ itself is the same on every computer, the one of the repository: the release 5.3.8 with the fixes of the lab (see
`lab/README.md`, "PyMoDAQ itself"). `python lab/install_lab.py` installs it in place of the one of the lists (editable, as
`5.3.8+lab`), and `git pull` updates it.

What the two computers had changed in their installed plugins is now part of the plugins of this repository:

* PC 1: `pymodaq_plugins_oceaninsight/hardware/seabreeze_utils.py` opens the USB devices one at a time (two spectrometers
  connected together corrupted each other's answers), and `libusb_fix.pth` (the DLL folder of `libusb-package`) is done by
  the plugin itself on Windows (`prepare_usb`), nothing is to be put in `site-packages`. (The `SEABREEZE_BACKEND` variable
  which that file also set is not read by python-seabreeze: the plugin chooses the backend of each spectrometer itself.)
* PC 2: the image of the camera in ThermoSpectro is shown by the image viewer of PyMoDAQ (colour channels, histogram,
  levels...). Its launchers `zelux.bat` and `zeluxspec.bat` (they started the presets `ThermoZeluxMockThermo` and
  `ThermoZeluxMockSpectroMockThermo`, a Zelux camera with a Mock thermal controller, alone or with a Mock spectrometer) were
  replaced by the five commands: `thermo_camera --thermostat-plugin Mock` and `thermo_camera_spectro --thermostat-plugin
  Mock` are what they did with the instruments looked for (add `--camera-plugin Thorlabs_TSI` for the Zelux).
