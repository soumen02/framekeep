"""Public test categories shared by local pytest runs and GitHub Actions."""

from pathlib import Path

import pytest

CATEGORIES = {
    "test_db.py": "safety",
    "test_apply.py": "safety",
    "test_scope.py": "safety",
    "test_runs.py": "safety",
    "test_link.py": "protocol",
    "test_dry_run.py": "media",
    "test_vision.py": "media",
    "test_video_time.py": "media",
}

NATIVE_TESTS = {
    "test_an_hdr_clip_stays_hdr_with_dolby_vision",
    "test_a_prores_clip_becomes_hevc_and_a_slow_motion_clip_keeps_every_frame",
    "test_native_edits_and_cache",
    "test_an_edited_clip_is_offered_but_never_suggested",
    "test_an_edited_clip_is_compressed_from_its_edited_version_and_stays_marked_edited",
    "test_prores_and_slow_motion_from_the_phone_are_flagged_listed_and_counted_apart",
    "test_storage_pause_joins_overlapping_encoder_and_preserves_ready_copy",
}


def pytest_collection_modifyitems(items):
    for item in items:
        category = CATEGORIES.get(Path(str(item.path)).name)
        if category:
            item.add_marker(getattr(pytest.mark, category))
        if item.originalname in NATIVE_TESTS:
            item.add_marker(pytest.mark.native)


def pytest_runtest_setup(item):
    if item.get_closest_marker("native") and item.originalname != "test_native_edits_and_cache":
        from photocleaner import video

        if video.helper() is None:
            pytest.skip("Apple AVFoundation encoder helper unavailable")
