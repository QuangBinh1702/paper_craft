"""Shared setup: every test works in data/_pytest, never in the user's real projects."""
import os, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "data" / "_pytest"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True)
os.environ["XUONGGIAY_DATA"] = str(TMP)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import pytest
from server import core, pipeline  # noqa: E402

assert core.DATA == TMP, "the test data folder is not in use; refusing to touch real projects"


def pytest_addoption(parser):
    parser.addoption("--runslow", action="store_true", help="also run the tests that need minutes and the real tools")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--runslow"):
        return
    skip = pytest.mark.skip(reason="slow: run with --runslow")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


def pytest_sessionfinish(session, exitstatus):
    if exitstatus == 0:
        shutil.rmtree(TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_settings():
    """Each test starts from the default settings."""
    (core.DATA / "settings.json").unlink(missing_ok=True)
    yield


@pytest.fixture
def make_project():
    def make(style="giaybo", fmt="reel", narrs=("Chú thỏ giấy bước ra khỏi hang. Trời đã sáng.", "Rồi chú gặp một con rùa."), **kw):
        p = core.new_project("Phim thử", style, fmt, "một ý tưởng thử")
        p["script"] = dict(title="Phim thử", logline="Thỏ gặp rùa.", theme="Chậm mà chắc.", world="Khu rừng giấy buổi sớm.",
                           palette=["#112233", "#445566"], characters=[dict(name="Thỏ", look="thỏ trắng, khăn đỏ")], caption="")
        p["scenes"] = [dict(id=f"s{i + 1:02d}", beat=f"Nhịp {i + 1}", visual=f"cảnh số {i + 1}", narration=n, motion="lia chậm",
                            image_prompt=f"paper cutout style, scene {i + 1}", motion_prompt="slow pan") for i, n in enumerate(narrs)]
        p.update(kw)
        return core.save_project(p)
    return make


@pytest.fixture
def job():
    return core.Job("p_00000000", "test", "test")


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from server.app import app
    with TestClient(app) as c:
        yield c
