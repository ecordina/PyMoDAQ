"""No image of a camera is dropped without being counted, an image which comes after its readout was given up is recorded,
the file says why a readout got nothing, and a camera is never given up on (so an experiment never stops) unless asked"""
import time

import pytest

from pymodaq_gui.parameter import Parameter

from pymodaq_plugins_thermospectro.camera import default_rect_rois
from pymodaq_plugins_thermospectro.unit import Problem, Unit, UnitState
from pymodaq_plugins_thermospectro.unit_settings import CAMERA, CameraSettings, UnitSettings, unit_definition

from test_camera import Bench, bench  # noqa: F401  (bench is a fixture)
from test_camera_exposure import run, wait_run
from test_camera_time import record_snaps

pytestmark = pytest.mark.filterwarnings('ignore')


class FakeBuffer:
    """The buffer of images of pylablib's ThorlabsTLCamera, as far as its counts go: (received, lost on the way, kept)"""

    def __init__(self):
        self.received = self.lost = 0

    def get_status(self):
        return self.received, self.lost, 1


class FakeDriver:
    def __init__(self):
        self._buffer = FakeBuffer()


def with_driver(bench: Bench) -> FakeBuffer:
    """The fake camera gets a driver whose counts the test sets (find_controller looks at detector.controller)"""
    bench.camera.controller = FakeDriver()
    return bench.camera.controller._buffer


def give_up(bench: Bench, asked_ago=0.01):
    """A readout asked for `asked_ago` s ago which is given up now (a moment ago: earlier would be before the experiment
    began, and its image would not be part of it)"""
    bench.unit._pending = (time.time() - asked_ago, time.monotonic() - asked_ago, 20.)
    bench.unit._driver_at_ask = bench.unit._driver_status()
    bench.unit._on_miss()


class TestAnImageAfterItsReadoutWasGivenUp:
    def test_it_is_recorded_for_that_readout(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        done = len(bench.measurements)
        give_up(bench)
        assert bench.unit.n_lost == 1

        bench.camera._answer()  # (the image of the readout comes after all)

        assert len(bench.measurements) == done + 1
        assert bench.unit.n_recovered == 1 and bench.unit.n_lost == 0 and bench.unit.n_missed == 0
        assert any('had been given up came' in text and 'it is recorded' in text for text in bench.journal)
        assert not any('delivers images again after' in text for text in bench.journal)  # (it is not a missed one)

    def test_it_has_its_own_time(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        give_up(bench)

        bench.camera._answer()

        assert abs(bench.measurements[-1].t - time.time()) < 0.5  # (the time the image came, not the one it was asked)

    def test_the_readout_asked_again_is_still_made(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        give_up(bench)
        snaps = bench.camera.snaps

        bench.camera._answer()

        bench.qtbot.waitUntil(lambda: bench.camera.snaps > snaps, timeout=3000)  # (one exposure after the give-up)

    def test_one_which_comes_too_long_after_is_not_recorded_but_counted(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        give_up(bench, asked_ago=bench.unit.RECOVER_WINDOW * bench.unit.pending_timeout() + 5.)
        done = len(bench.measurements)

        bench.camera._answer()

        assert len(bench.measurements) == done and bench.unit.n_recovered == 0
        assert bench.unit.n_unrecorded == 1 and bench.unit.n_lost == 1
        assert '1 images not recorded' in bench.unit.status_text()

    def test_when_the_retry_was_waiting_both_images_are_recorded(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        done = len(bench.measurements)
        give_up(bench)
        bench.unit._resume_timer.stop()
        bench.unit._pending = (time.time(), time.monotonic(), 20.)  # (the readout asked for again, waiting)

        bench.camera._answer()  # (the late image: taken for the readout which waits)
        bench.camera._answer()  # (the image of that readout: the late one of the readout given up)

        assert len(bench.measurements) == done + 2
        assert bench.unit.n_recovered == 1 and bench.unit.n_lost == 0 and bench.unit.n_unrecorded == 0

    def test_a_slow_camera_loses_no_image(self, qtbot):
        """Every readout is given up before its image comes (0.3 s against 0.5 s): each image is recorded all the same"""
        bench = Bench(qtbot, delay=500)
        try:
            bench.settings.child('integration_time').setValue(500.)
            bench.settings.child('restart_after').setValue(0)  # (never restarted: only the give-ups)
            answered = []
            answer = bench.camera._answer

            def counted():
                answered.append(time.monotonic())
                answer()
            bench.camera._answer = counted
            run(bench, readout=3.)
            bench.unit.pending_timeout = lambda: 0.3
            began = time.monotonic()
            qtbot.wait(3000)
            bench.unit._release()

            delivered = len([t for t in answered if t > began])
            recorded = len(bench.measurements) - bench.base
            assert delivered >= 3 and recorded >= delivered - 1  # (the last one may still be on its way)
            assert bench.unit.n_recovered >= 2 and bench.unit.n_unrecorded == 0
        finally:
            if bench.unit.state != UnitState.IDLE:
                bench.unit._release()


class TestAnImageNobodyAskedFor:
    def test_during_an_experiment_it_is_counted(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        done = len(bench.measurements)

        bench.camera._answer()  # (no readout waits: the grab button of the module, for instance)

        assert len(bench.measurements) == done and bench.unit.n_unrecorded == 1

    def test_in_the_live_view_it_is_not(self, bench):
        bench.settings.child('readout_time').setValue(3.)
        bench.unit.start_live(time.time())
        bench.qtbot.waitUntil(lambda: bench.unit.ready, timeout=10000)
        bench.qtbot.waitUntil(lambda: bench.unit._pending is None, timeout=3000)

        bench.camera._answer()

        assert bench.unit.n_unrecorded == 0

    def test_the_counters_start_with_the_experiment(self, bench):
        bench.unit.n_unrecorded, bench.unit.n_recovered, bench.unit.n_driver_lost = 3, 2, 1
        bench.unit._given_up = (0., 0., 20.)

        bench.unit.reset_counters()

        assert (bench.unit.n_unrecorded, bench.unit.n_recovered, bench.unit.n_driver_lost) == (0, 0, 0)
        assert bench.unit._given_up is None


class TestTheDriverCounts:
    def test_images_lost_between_the_camera_and_the_computer_are_counted(self, bench):
        buffer = with_driver(bench)
        buffer.received = 10
        run(bench, readout=3.)
        wait_run(bench, 1)

        buffer.received, buffer.lost = 12, 3
        bench.unit._pending = (time.time(), time.monotonic(), 20.)
        bench.camera._answer()

        assert bench.unit.n_driver_lost == 3
        assert '3 images lost between the camera and the computer' in bench.unit.status_text()

    def test_a_driver_armed_again_counts_from_zero(self, bench):
        buffer = with_driver(bench)
        buffer.received, buffer.lost = 50, 4
        run(bench, readout=3.)
        wait_run(bench, 1)

        buffer.received, buffer.lost = 2, 1  # (cleared and armed again: it counts from zero)
        bench.unit._pending = (time.time(), time.monotonic(), 20.)
        bench.camera._answer()

        assert bench.unit.n_driver_lost == 1  # (not the 4 of before the experiment)

    def test_what_was_lost_before_the_experiment_is_not_counted(self, bench):
        buffer = with_driver(bench)
        buffer.received, buffer.lost = 50, 7

        run(bench, readout=3.)
        wait_run(bench, 1)

        assert bench.unit.n_driver_lost == 0

    def test_a_camera_without_such_a_driver(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)

        assert bench.unit._driver_status() is None and bench.unit.n_driver_lost == 0
        assert Unit._driver_status(bench.unit) is None  # (a spectrometer: nothing)


class TestWhyAReadoutGotNothing:
    def test_the_camera_sent_nothing(self, bench):
        buffer = with_driver(bench)
        buffer.received = 5
        run(bench, readout=3.)
        wait_run(bench, 1)

        give_up(bench)

        assert any('the camera sent no image since the readout was asked for' in text for text in bench.journal)

    def test_the_images_did_not_reach_the_readout(self, bench):
        buffer = with_driver(bench)
        buffer.received = 5
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.unit._pending = (time.time() - 0.01, time.monotonic() - 0.01, 20.)
        bench.unit._driver_at_ask = bench.unit._driver_status()
        buffer.received, buffer.lost = 7, 1

        bench.unit._on_miss()

        note = next(text for text in bench.journal if 'no image came back' in text)
        assert 'the driver received 2 images' in note and '(1 lost on the way)' in note and 'none reached the readout' in note

    def test_all_lost_on_the_way(self, bench):
        buffer = with_driver(bench)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.unit._pending = (time.time() - 0.01, time.monotonic() - 0.01, 20.)
        bench.unit._driver_at_ask = bench.unit._driver_status()
        buffer.lost = 2

        bench.unit._on_miss()

        assert any('the camera sent 2 images since, all lost on the way' in text for text in bench.journal)

    def test_said_once_for_a_series(self, bench):
        with_driver(bench)
        bench.settings.child('restart_after').setValue(5)
        run(bench, readout=3.)
        wait_run(bench, 1)

        give_up(bench)
        bench.unit._resume_timer.stop()
        give_up(bench)

        assert len([text for text in bench.journal if 'no image came back' in text]) == 1

    def test_nothing_is_written_without_a_driver(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)

        give_up(bench)

        assert not any('no image came back' in text for text in bench.journal)


class TestTheHourlyNote:
    def test_it_says_what_went_wrong(self, bench):
        buffer = with_driver(bench)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.unit.LATENCY_REPORT_EVERY = 3600.
        bench.unit._window[0] = time.monotonic()
        give_up(bench)  # (a readout missed...)
        bench.camera._answer()  # (... recorded all the same)
        bench.unit._pending = None
        bench.camera._answer()  # (an image nobody asked for)
        buffer.received, buffer.lost = 3, 2
        bench.unit._pending = (time.time(), time.monotonic(), 20.)
        bench.camera._answer()  # (two lost on the way)

        bench.unit.LATENCY_REPORT_EVERY = 0.
        bench.unit._pending = (time.time(), time.monotonic(), 20.)
        bench.camera._answer()

        note = next(text for text in bench.journal if text.startswith('Camera: in the last '))
        assert '1 images recorded after their readout had been given up' in note
        assert '1 images came when no readout waited for them (not recorded)' in note
        assert '2 images lost between the camera and the computer' in note
        assert 'readouts missed' not in note  # (the one given up was recorded: it is not missed)

    def test_a_missed_readout_is_said(self, bench):
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.unit._window[0] = time.monotonic()

        give_up(bench)
        bench.unit.LATENCY_REPORT_EVERY = 0.
        bench.unit._report_latency()

        assert any('1 readouts missed' in text for text in bench.journal)

    def test_nothing_for_an_hour_where_all_went_well(self, bench):
        run(bench, readout=0.1)
        bench.unit.LATENCY_REPORT_EVERY = 0.3
        bench.unit._window[0] = time.monotonic()

        wait_run(bench, 8)

        assert not [text for text in bench.journal if text.startswith('Camera: in the last ')]


class TestNeverGiveUp:
    @staticmethod
    def quick(bench: Bench, attempts=1):
        bench.unit.pending_timeout = lambda: 0.2
        bench.unit.REINIT_WAITS = (0.2,)
        bench.unit.REINIT_TIMEOUT = 0.4
        bench.settings.child('restart_after').setValue(1)
        bench.settings.child('restart_attempts').setValue(attempts)
        bench.problems = []
        bench.unit.problem.connect(lambda unit, kind, message: bench.problems.append((kind, message)))

    def test_it_is_the_default_of_a_camera_not_of_a_spectrometer(self, qapp):
        camera = CameraSettings(Parameter.create(**unit_definition(3, default_rect_rois(3), kind=CAMERA)), 3)
        spectrometer = UnitSettings(Parameter.create(**unit_definition(1, [])), 1)

        assert camera.keep_trying and not spectrometer.keep_trying
        assert 'never declared lost' in camera.child('keep_trying').opts['tip']

    def test_a_tree_of_an_older_version_never_gives_up_a_camera(self, qapp):
        camera = CameraSettings(Parameter.create(**unit_definition(3, default_rect_rois(3), kind=CAMERA)), 3)
        camera.param.removeChild(camera.child('keep_trying'))
        spectrometer = UnitSettings(Parameter.create(**unit_definition(1, [])), 1)
        spectrometer.param.removeChild(spectrometer.child('keep_trying'))

        assert camera.keep_trying and not spectrometer.keep_trying

    def test_it_can_be_changed_during_an_experiment(self, bench):
        bench.settings.lock(True)

        assert bench.settings.child('keep_trying').opts['enabled']

    def test_a_camera_which_never_answers_is_not_lost(self, bench):
        self.quick(bench)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.camera.silent = True  # (it stops sending images, and a restart does not fix it)

        bench.qtbot.waitUntil(lambda: bench.unit.n_reinits >= 3, timeout=20000)

        assert not bench.unit.failed and not bench.problems and bench.unit.state == UnitState.RUNNING
        assert any('it is not given up (Never give up)' in text for text in bench.journal)
        assert any('it is never given up' in text for text in bench.journal)

    def test_it_is_read_again_as_soon_as_it_answers(self, bench):
        self.quick(bench)
        run(bench, readout=0.5)
        wait_run(bench, 1)
        bench.camera.silent = True
        bench.qtbot.waitUntil(lambda: bench.unit._rests >= 1, timeout=20000)
        done = len(bench.measurements)

        bench.camera.silent = False

        bench.qtbot.waitUntil(lambda: len(bench.measurements) > done + 1, timeout=20000)
        assert bench.unit._rests == 0 and bench.unit._attempts == 0 and not bench.unit.failed

    @pytest.mark.errors_expected
    def test_unticked_it_is_lost_as_before(self, bench):
        self.quick(bench)
        bench.settings.child('keep_trying').setValue(False)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.camera.silent = True

        bench.qtbot.waitUntil(lambda: bench.unit.failed, timeout=20000)

        assert bench.problems and bench.problems[0][0] == Problem.SPECTROMETER

    @pytest.mark.errors_expected
    def test_a_camera_which_cannot_be_initialized_is_tried_again_and_again(self, bench):
        self.quick(bench)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.camera.silent = True
        bench.camera.init_fails = 1000  # (it cannot be initialized any more)

        bench.qtbot.waitUntil(lambda: bench.unit._reinit_failures >= 3, timeout=20000)

        assert not bench.unit.failed and not bench.problems
        assert any('attempt' in text and 'it is never given up' in text for text in bench.journal)

    def test_the_readouts_of_the_rest_are_missed_ones(self, bench):
        self.quick(bench)
        run(bench, readout=0.1)
        wait_run(bench, 1)
        bench.camera.silent = True
        bench.qtbot.waitUntil(lambda: bench.unit._rests >= 1, timeout=20000)
        bench.camera.silent = False

        bench.qtbot.waitUntil(lambda: bench.unit._rests == 0, timeout=20000)

        assert bench.unit.n_missed >= 3  # (the time it was down, at 0.1 s per readout, is counted)


    def test_an_image_during_a_rest_ends_it_without_a_restart(self, bench):
        self.quick(bench)
        bench.unit.REINIT_WAITS = (30.,)  # (a long rest: the test ends it before)
        run(bench, readout=3.)
        wait_run(bench, 1)
        bench.camera.silent = True
        bench.qtbot.waitUntil(lambda: bench.unit._resting, timeout=20000)
        restarts = bench.unit.n_reinits
        bench.camera.silent = False

        bench.camera._answer()  # (an image comes during the rest)

        assert not bench.unit._resting and not bench.unit._reiniting
        assert not bench.unit._reinit_retry_timer.isActive()
        done = len(bench.measurements)
        bench.qtbot.waitUntil(lambda: len(bench.measurements) > done, timeout=5000)  # (read out again, at once)
        assert bench.unit.n_reinits == restarts  # (no need to initialize it again)

    def test_the_time_without_data_does_not_stop_it_either(self, qtbot):
        """With Restart after missed at 0 the experiment watches the time without data: not for a camera never given up"""
        bench = Bench(qtbot, thermostat=False)  # (only the camera is watched)
        try:
            bench.settings.child('restart_after').setValue(0)
            run(bench, readout=3.)
            wait_run(bench, 1)
            long_after = time.monotonic() + 3600.

            assert bench.unit.silent_for(long_after, 30.) is None

            bench.settings.child('keep_trying').setValue(False)
            found = bench.unit.silent_for(long_after, 30.)
            assert found is not None and found[0] == Problem.SPECTROMETER
        finally:
            bench.unit._release()

    def test_a_camera_dead_for_days_does_not_fill_the_observations(self):
        written = [count for count in range(1, 200) if Unit._journals_retry(count)]

        assert written[:4] == [1, 2, 3, 4]  # (30 s, 1 min, 2 min, 5 min)
        assert written[4:7] == [12, 24, 36]  # (then once an hour: one rest in twelve, at 5 min each)


class TestTheSnapsAreNeverTwoAtOnce:
    def test_a_recovered_image_does_not_make_a_second_readout_wait(self, bench):
        asked = record_snaps(bench)
        run(bench, readout=3.)
        wait_run(bench, 1)
        give_up(bench)

        bench.camera._answer()
        bench.qtbot.waitUntil(lambda: bench.unit._pending is not None, timeout=3000)  # (the readout asked again)

        assert bench.camera.max_in_flight <= 1 and len(asked) >= 2
