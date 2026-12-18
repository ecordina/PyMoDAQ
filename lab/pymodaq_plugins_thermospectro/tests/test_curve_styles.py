"""The curves of the ROIs (and of the temperature) are drawn as lines, as points, or both: "Draw the ROIs as" in the
settings of each unit, or the menu of its plot (right click)"""
import numpy as np
import pytest
from qtpy import QtCore

from pymodaq_gui.parameter import Parameter

from pymodaq_plugins_thermospectro.rois import Roi, default_rois
from pymodaq_plugins_thermospectro.unit_settings import UnitSettings, unit_definition
from pymodaq_plugins_thermospectro.views import CameraView, UnitView
from pymodaq_plugins_thermospectro.widgets import (CURVE_STYLES, LINES, LINES_AND_POINTS, POINT_SIZE, POINT_SIZES,
                                                   POINTS, CurvesPlot)

from test_hold_and_log import Bench


def has_line(curve) -> bool:
    pen = curve.opts['pen']
    return pen is not None and pen.style() != QtCore.Qt.PenStyle.NoPen


def has_points(curve) -> bool:
    return curve.opts['symbol'] is not None


def hollow(curve) -> bool:
    brush = curve.opts['symbolBrush']
    return brush is None or brush.style() == QtCore.Qt.BrushStyle.NoBrush


@pytest.fixture
def plot(qtbot):
    widget = CurvesPlot('time', 'min', 'ROIs', '')
    qtbot.addWidget(widget)
    widget.set_curves([('a', '#1f77b4', False), ('b', '#ff7f0e', False)])
    widget.set_secondary_curves([('temperature', '#d62728', False), ('set-point', '#d62728', True)])
    x = np.arange(5.)
    widget.set_data(x, [x, 2 * x])
    widget.set_secondary_data(x, [x + 20., x + 21.])
    return widget


def every_curve(plot):
    return plot.curves + plot.secondary_curves


class TestThePlot:
    def test_lines_by_default(self, plot):
        assert plot.style == LINES and plot.style_actions[LINES].isChecked()
        assert all(has_line(curve) and not has_points(curve) for curve in every_curve(plot))

    def test_a_point_for_each_measurement_and_no_line(self, plot):
        plot.set_style(POINTS)

        for curve in every_curve(plot):
            assert has_points(curve) and not has_line(curve)
            assert curve.opts['symbolSize'] == POINT_SIZE
        assert plot.curves[1].scatter.isVisible() and len(plot.curves[1].scatter.data) == 5
        assert plot.style_actions[POINTS].isChecked() and not plot.style_actions[LINES].isChecked()

    def test_both(self, plot):
        plot.set_style(LINES_AND_POINTS)

        assert all(has_points(curve) and has_line(curve) for curve in every_curve(plot))

    def test_and_back_to_lines(self, plot):
        plot.set_style(POINTS)
        plot.set_style(LINES)

        assert all(has_line(curve) and not has_points(curve) for curve in every_curve(plot))
        assert not plot.curves[0].scatter.isVisible()

    def test_the_points_have_the_color_of_their_curve_and_the_set_point_is_hollow(self, plot):
        plot.set_style(POINTS)

        assert plot.curves[1].opts['symbolPen'].color().name() == '#ff7f0e'
        assert plot.curves[1].opts['symbolBrush'].color().name() == '#ff7f0e' and not hollow(plot.curves[1])
        assert hollow(plot.secondary_curves[1]) and not hollow(plot.secondary_curves[0])  # (the set-point: dashed)

    def test_the_dashed_line_stays_dashed(self, plot):
        plot.set_style(LINES_AND_POINTS)

        assert plot.secondary_curves[1].opts['pen'].style() == QtCore.Qt.PenStyle.DashLine
        assert plot.secondary_curves[0].opts['pen'].style() == QtCore.Qt.PenStyle.SolidLine

    def test_the_curves_made_afterwards_have_the_style(self, plot):
        plot.set_style(POINTS)

        plot.set_curves([('c', '#2ca02c', False)])
        plot.set_secondary_curves([('temperature', '#d62728', False)])

        assert all(has_points(curve) and not has_line(curve) for curve in every_curve(plot))

    def test_the_legend_shows_the_style_too(self, plot):
        plot.set_style(POINTS)

        samples = [sample.item for sample, _ in plot.legend.items]
        assert all(has_points(item) for item in samples)

    def test_the_menu_of_the_plot_asks_for_a_style(self, plot, qtbot):
        texts = [action.text() for action in plot.style_menu.actions() if not action.isSeparator()]
        assert texts[:3] == list(CURVE_STYLES)
        assert plot.style_menu in [action.menu() for action in plot.getPlotItem().getViewBox().menu.actions()]

        with qtbot.waitSignal(plot.style_requested) as asked:
            plot.style_actions[POINTS].trigger()

        assert asked.args == [POINTS]

    def test_the_same_menu_offers_the_size_of_the_points(self, plot):
        texts = [action.text() for action in plot.style_menu.actions()]

        assert [f'{size} px' for size in POINT_SIZES] == texts[-len(POINT_SIZES):]
        assert 'Size of the points' in texts  # (the title of the section)
        assert plot.size_actions[POINT_SIZE].isChecked()

    def test_a_size_chosen_in_the_menu_is_given_to_every_point(self, plot, qtbot):
        plot.set_style(LINES_AND_POINTS)

        with qtbot.waitSignal(plot.point_size_changed) as told:
            plot.size_actions[12].trigger()

        assert told.args == [12] and plot.point_size == 12
        assert all(curve.opts['symbolSize'] == 12 for curve in every_curve(plot))
        assert plot.size_actions[12].isChecked() and not plot.size_actions[POINT_SIZE].isChecked()

    def test_the_size_is_kept_for_the_next_curves_and_when_the_style_changes(self, plot):
        plot.set_point_size(2)

        plot.set_style(POINTS)
        plot.set_curves([('c', '#2ca02c', False)])

        assert all(curve.opts['symbolSize'] == 2 for curve in every_curve(plot))

    def test_the_size_can_be_chosen_while_lines_are_drawn_and_shows_with_the_points(self, plot):
        plot.size_actions[8].trigger()

        assert all(not has_points(curve) for curve in every_curve(plot))  # (still lines)
        plot.set_style(POINTS)
        assert all(curve.opts['symbolSize'] == 8 for curve in every_curve(plot))

    def test_a_size_must_be_positive(self, plot):
        with pytest.raises(ValueError):
            plot.set_point_size(0)

        assert plot.point_size == POINT_SIZE

    def test_an_unknown_style_is_refused(self, plot):
        with pytest.raises(ValueError):
            plot.set_style('Bars')

        assert plot.style == LINES


class TestTheSetting:
    @pytest.fixture
    def settings(self):
        return UnitSettings(Parameter.create(**unit_definition(1, default_rois(1))), 1)

    def test_lines_by_default(self, settings):
        assert settings.plot_style == LINES
        assert settings.param.child('plot_style').opts['limits'] == list(CURVE_STYLES)

    def test_it_is_next_to_plot_the_temperature(self, settings):
        names = [child.name() for child in settings.param.children()]

        assert names.index('plot_style') == names.index('plot_temperature') + 1

    def test_it_is_a_change_of_its_own_kind(self, settings):
        assert settings.classify(settings.param.child('plot_style')) == ('plot_style', None)

    def test_it_can_be_changed_during_an_experiment(self, settings):
        settings.lock(True)

        assert settings.param.child('plot_style').opts.get('enabled', True)
        assert not settings.param.child('readout_time').opts.get('enabled', True)  # (what may not change is locked)

    def test_a_tree_of_an_older_version_draws_lines(self, settings):
        settings.param.removeChild(settings.param.child('plot_style'))

        assert settings.plot_style == LINES


class TestTheView:
    @pytest.fixture
    def bench(self, qtbot):
        bench = Bench(qtbot)
        bench.settings.set_rois([Roi('Blue', 440., 460.), Roi('Green', 520., 540.)])
        yield bench
        bench.unit._release()

    def view(self, qtbot, bench, kind=UnitView):
        view = kind(bench.unit)
        qtbot.addWidget(view.curves_plot)
        view.update_definitions()
        return view

    def test_the_plot_starts_with_the_setting_of_the_unit(self, qtbot, bench):
        bench.settings.child('plot_style').setValue(LINES_AND_POINTS)

        view = self.view(qtbot, bench)

        assert view.curves_plot.style == LINES_AND_POINTS
        assert all(has_points(curve) and has_line(curve) for curve in view.curves_plot.curves)

    def test_the_menu_of_the_plot_changes_the_setting_of_the_unit(self, qtbot, bench):
        view = self.view(qtbot, bench)

        view.curves_plot.style_actions[POINTS].trigger()

        assert bench.settings.plot_style == POINTS

    def test_the_curves_made_again_keep_the_style(self, qtbot, bench):
        view = self.view(qtbot, bench)
        view.set_plot_style(POINTS)

        bench.settings.set_rois([Roi('Red', 640., 660.)])
        view.update_definitions()

        assert [curve.name() for curve in view.curves_plot.curves] == ['Red']
        assert all(has_points(curve) and not has_line(curve) for curve in view.curves_plot.curves)

    def test_a_tree_of_an_older_version_changes_the_plot_alone(self, qtbot, bench):
        view = self.view(qtbot, bench)
        bench.settings.param.removeChild(bench.settings.param.child('plot_style'))

        view.curves_plot.style_actions[POINTS].trigger()

        assert view.curves_plot.style == POINTS


class TestTheCamera:
    def test_its_plot_of_the_rois_has_the_choice_too(self, qtbot):
        bench = Bench(qtbot, camera=True)
        try:
            bench.settings.child('plot_style').setValue(POINTS)
            view = CameraView(bench.unit)
            qtbot.addWidget(view.curves_plot)
            view.update_definitions()

            assert view.curves_plot.style == POINTS and view.curves_plot.curves
            assert all(has_points(curve) and not has_line(curve) for curve in view.curves_plot.curves)
        finally:
            bench.unit._release()
