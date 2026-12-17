"""Receiver read boundaries must not bias the steady-state bandwidth estimate."""
import pytest

pytestmark = pytest.mark.unit
from live.measurement import steady_rate


@pytest.mark.parametrize('spacing', [0, .00001, .001])
def test_one_arrival_split_into_reads_does_not_inflate_rate(spacing):
    # 64 KiB every 1.024s = exactly 500 binary kbps. Each arrives as 8 reads.
    timeline = [(batch * 1.024 + i * spacing, (batch-1)*65536+(i+1)*8192)
                for batch in range(1, 7) for i in range(8)]
    got = steady_rate(timeline, timeline[-1][0])
    assert abs(got/500-1) < .01, got


def test_short_sample_is_unusable():
    assert steady_rate([(.1, 100)], .1) is None


def test_short_soak_startup_growth_is_not_a_persistent_leak_claim():
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows sampler')
    from perf.soak import resource_issues
    assert resource_issues(2.812, 0, -1.34, 2.55, 0, smoke=True) == []
    assert resource_issues(2.812, 0, -1.34, 2.55, 0) == ['RSS 增长过快']


def test_short_soak_still_rejects_extreme_growth():
    import sys
    if sys.platform != 'win32':
        pytest.skip('Windows sampler')
    from perf.soak import resource_issues
    assert resource_issues(0, 0, 0, 81, 401, smoke=True) == ['RSS 增长过快', '句柄增长过快']
