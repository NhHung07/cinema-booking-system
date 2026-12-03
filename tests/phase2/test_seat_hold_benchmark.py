from itertools import islice

from experiments.phase2.config import build_matrix, variant_environment
from experiments.phase2.dataset import DatasetSpec, allocation_pair, build_manifest, seat_hold_waves


def test_baseline_includes_every_scenario_load_and_repeat():
    smoke = build_matrix("seat-hold-smoke")
    assert {(run.scenario, run.users) for run in smoke} == {("H1", 10), ("H2", 10), ("H3", 10)}
    matrix = build_matrix("seat-hold-baseline")
    assert len(matrix) == len({
        (run.scenario, run.users, run.repeat) for run in matrix
    }) == 27
    comparison = build_matrix("seat-hold-compare")
    assert len(comparison) == 54
    for i in range(0, len(comparison), 2):
        first, second = comparison[i:i + 2]
        assert (first.scenario, first.users, first.repeat) == (second.scenario, second.users, second.repeat)
        assert {first.variant, second.variant} == {"D-showtime", "D-seat"}
        assert variant_environment(first.variant, "test") == variant_environment(second.variant, "test")


def test_waves_allocate_free_seats_and_do_not_reuse_previous_allocations():
    spec = DatasetSpec(rooms=2, seats_per_room=12, showtimes=12, bookings=5)
    manifest = build_manifest(spec)
    for scenario, num_allocations, num_showtimes in [("H1", 4, 1), ("H2", 1, 1), ("H3", 4, 4)]:
        waves = list(islice(seat_hold_waves(manifest, scenario, users=4), 6))
        assert len(waves) == 6
        seen = set()
        for wave in waves:
            assert len(wave) == len(set(wave)) == num_allocations
            showtimes = {allocation_pair(allocation, spec)[0] for allocation in wave}
            assert len(showtimes) == num_showtimes
            assert not seen.intersection(wave)
            assert not set(manifest["background"]).intersection(wave)
            seen.update(wave)
