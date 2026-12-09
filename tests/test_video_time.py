from photocleaner import video_time


def test_estimate_calibrates_for_size_transfer_only_and_fixed_per_clip_cost():
    batches = [[2, 1.0, 0], [4, 1.2, .5], [9, .5, .4], [6, 1, .1], [15, .2, 1.1], [25, 0, 1]]
    samples = [(x, x[0] + 80 * x[1] + 30 * x[2]) for x in batches]
    assert video_time.fit_seconds(samples, [50, 2, 1]) == 240
    assert video_time.fit_seconds(samples[:3], [50, 2, 1]) is None
    assert video_time.fit_seconds(samples, [5000, 2, 1]) is None
    assert video_time.fit_seconds([([1, 1, 0], 80)] * 6, [10, 1, 1]) is None
    assert video_time.workload([{"source_bytes": 500000000, "prepared": ["p", 1, 2, 100000000, 3]},
                               {"preset": "asis", "source_bytes": 400000000}]) == [2, 0, .5]
