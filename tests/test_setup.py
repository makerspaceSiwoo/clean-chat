"""첫 실행 준비(core/setup.py, ui/setup.py): Gemini · TypeSafe Jev API 키 필수 입력과 analyze 모델 내려받기."""

import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from clean_chat.core import setup
from clean_chat.core.config import JEV_KEY, USER_ENV_KEYS, current_jev_key, current_llm_key, settings


@pytest.fixture
def no_llm_key(tmp_path, monkeypatch):
    """키가 없는 PC. 테스트가 저장한 키는 끝나면 환경 변수에서 지운다."""
    for key in USER_ENV_KEYS:
        monkeypatch.setenv(key, "")
    monkeypatch.setattr(settings, "llm_env", tmp_path / ".env")
    monkeypatch.delenv(setup.SKIP_ENV, raising=False)
    return tmp_path / ".env"


def test_setup_is_needed_until_key_and_model_are_ready(no_llm_key, monkeypatch):
    missing = ["classifier"]
    monkeypatch.setattr(setup, "runtime_ready", lambda: True)
    monkeypatch.setattr(setup, "missing_models", lambda: missing)
    assert setup.needed() and not setup.models_ready()  # 키도 모델도 없음
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    assert setup.needed()  # Gemini 키만 있음 → Jev 키도 받아야 한다
    monkeypatch.setenv(JEV_KEY, "ts_test-key-123456")
    assert setup.needed()  # 키만 있음 → 모델을 받아야 한다
    missing.clear()
    assert not setup.needed() and setup.models_ready()
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert setup.needed()  # 모델만 있음 → 키를 받아야 한다
    monkeypatch.setenv(setup.SKIP_ENV, "1")
    assert not setup.needed()  # CI 실행 확인용


def test_setup_without_model_packages_only_asks_for_key(no_llm_key, monkeypatch):
    """analyze extra 가 없는 개발 환경에서는 모델을 돌릴 수 없어 키만 확인한다."""
    monkeypatch.setattr(setup, "runtime_ready", lambda: False)
    monkeypatch.setattr(setup, "missing_models", lambda: pytest.fail("패키지 없이 모델을 확인함"))
    assert setup.needed()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    monkeypatch.setenv(JEV_KEY, "ts_test-key-123456")
    assert not setup.needed() and not setup.models_ready()


def test_weights_missing_follows_model_folder(tmp_path, monkeypatch):
    from clean_chat.modules.analyze import model, weights

    monkeypatch.setenv(model.ENV_VAR, str(tmp_path / "classifier"))
    assert weights.folder("classifier") == tmp_path / "classifier"
    assert weights.missing(["classifier"]) == ["classifier"]
    (tmp_path / "classifier").mkdir()
    for name in weights.FILES[:-1]:
        (tmp_path / "classifier" / name).write_text("x")
    assert weights.missing(["classifier"]) == ["classifier"]  # 파일 하나가 모자람
    (tmp_path / "classifier" / weights.FILES[-1]).write_text("x")
    assert weights.missing(["classifier"]) == []
    monkeypatch.setattr(setup, "APP_MODELS", ("classifier",))
    assert setup.downloaded_bytes() == len(weights.FILES)


def test_installed_app_removes_old_torch_weights(tmp_path, monkeypatch):
    """torch 로 돌던 앱이 받아 둔 model.safetensors(약 430MB)는 ONNX 를 다 받은 뒤 지운다. 개발 환경은 건드리지 않는다."""
    from clean_chat.modules.analyze import model, weights

    folder = tmp_path / "classifier"
    folder.mkdir()
    monkeypatch.setenv(model.ENV_VAR, str(folder))
    monkeypatch.setattr(setup, "APP_MODELS", ("classifier",))
    for name in [*weights.BASE_FILES, "model.safetensors"]:  # 예전 앱이 받은 파일들
        (folder / name).write_text("x")

    monkeypatch.setattr(setup.sys, "frozen", True, raising=False)
    assert setup.remove_unused_weights() == []  # ONNX 를 아직 다 받지 못했으면 남긴다
    (folder / "model.onnx").write_text("x")
    monkeypatch.delattr(setup.sys, "frozen")
    assert setup.remove_unused_weights() == []  # 개발 환경(학습에 safetensors 필요)
    monkeypatch.setattr(setup.sys, "frozen", True, raising=False)
    assert setup.remove_unused_weights() == [folder / "model.safetensors"]
    assert sorted(p.name for p in folder.iterdir()) == sorted(weights.FILES)


def _dialog(ops, name: str | None = "밤하늘별"):
    """준비 화면. 소환사명은 임시 설정 파일에 둔다 (실제 PC 의 설정을 건드리지 않게). name=None 이면 이름 없음."""
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from clean_chat.ui.setup import NAME_KEY, SetupDialog

    qt = QApplication.instance() or QApplication([])
    prefs = QSettings(str(Path(tempfile.mkdtemp()) / "prefs.ini"), QSettings.Format.IniFormat)
    if name:
        prefs.setValue(NAME_KEY, name)
    return qt, SetupDialog(ops, prefs=prefs)


def _ops(**changes):
    base = dict(
        runtime_ready=lambda: True,
        missing_models=lambda: [],
        expected_bytes=lambda: 0,
        downloaded_bytes=lambda: 0,
        download_models=lambda: None,
        INSTALL_HINT=setup.INSTALL_HINT,
    )
    return SimpleNamespace(**(base | changes))


def test_dialog_requires_key_before_start(no_llm_key):
    _qt, dialog = _dialog(_ops())
    assert dialog.model_state == "ready" and not dialog.btn_start.isEnabled()  # 모델이 있어도 키가 없으면 시작 불가
    dialog.key.setText("test-key-123456")
    assert not dialog.btn_start.isEnabled()  # Jev 키도 있어야 한다
    dialog.jev_key.setText("ts_test-key-7890")
    dialog.key.setText("bad key")
    dialog.btn_start.click()
    assert not dialog.result() and dialog.key.property("invalid") is True  # 공백이 든 키는 저장하지 않는다
    dialog.key.setText("test-key-123456")
    dialog.jev_key.setText("ts_bad key")
    dialog.btn_start.click()
    assert not dialog.result() and dialog.jev_key.property("invalid") is True
    dialog.jev_key.setText("ts_test-key-7890")
    assert dialog.btn_start.isEnabled()
    dialog.btn_start.click()
    assert dialog.result() and current_llm_key(no_llm_key) == "test-key-123456"
    assert current_jev_key(no_llm_key) == "ts_test-key-7890"
    saved = no_llm_key.read_text(encoding="utf-8")
    assert "test-key-123456" in saved and f"{JEV_KEY}=ts_test-key-7890" in saved


def test_dialog_requires_my_name(no_llm_key, monkeypatch):
    """소환사명이 없으면 시작할 수 없다. Riot ID 의 #태그는 떼고, 기본값 '나' 는 받지 않는다."""
    from clean_chat.ui.setup import NAME_KEY

    monkeypatch.setattr(settings, "my_name", settings.my_name)  # 테스트가 끝나면 되돌린다
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    monkeypatch.setenv(JEV_KEY, "ts_test-key-7890")
    _qt, dialog = _dialog(_ops(), name=None)
    assert dialog.name.text() == "" and not dialog.btn_start.isEnabled()
    dialog.name.setText("나")
    assert not dialog.btn_start.isEnabled() and "쓸 수 없습니다" in dialog.name_status.text()
    dialog.name.setText(" 밤하늘별#KR1 ")
    assert dialog.btn_start.isEnabled() and "'밤하늘별'" in dialog.name_status.text()
    dialog.btn_start.click()
    assert dialog.result() and dialog.prefs.value(NAME_KEY) == "밤하늘별" and settings.my_name == "밤하늘별"


def test_clean_name_drops_riot_tag():
    from clean_chat.core.config import clean_name, name_ready

    assert clean_name(" 밤하늘별#KR1 ") == "밤하늘별" and clean_name("달빛  고양이") == "달빛 고양이"
    assert not name_ready("") and not name_ready("나") and name_ready("밤하늘별")


def test_dialog_uses_saved_keys(no_llm_key, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    monkeypatch.setenv(JEV_KEY, "ts_test-key-7890")
    _qt, dialog = _dialog(_ops())
    assert dialog.btn_start.isEnabled() and dialog.jev_key_status.text() == "저장된 키를 사용합니다."


def test_dialog_downloads_missing_model_then_allows_start(no_llm_key, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    monkeypatch.setenv(JEV_KEY, "ts_test-key-7890")
    missing, calls = ["classifier"], []

    def download():
        calls.append("download")
        if len(calls) == 1:
            raise OSError("연결 끊김")
        missing.clear()

    qt, dialog = _dialog(
        _ops(missing_models=lambda: list(missing), download_models=download, expected_bytes=lambda: 10)
    )

    def wait(state):
        deadline = time.monotonic() + 5
        while dialog.model_state != state and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(0.01)
        assert dialog.model_state == state

    wait("failed")  # 처음에는 자동으로 받기 시작했다가 실패
    assert not dialog.btn_start.isEnabled() and not dialog.btn_retry.isHidden()
    assert "연결 끊김" in dialog.model_status.text()
    dialog.btn_retry.click()
    wait("ready")
    assert calls == ["download", "download"] and dialog.btn_start.isEnabled() and dialog.btn_retry.isHidden()


def test_dialog_explains_missing_model_packages(no_llm_key, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    monkeypatch.setenv(JEV_KEY, "ts_test-key-7890")
    _qt, dialog = _dialog(_ops(runtime_ready=lambda: False))
    assert dialog.model_state == "unavailable" and dialog.btn_start.isEnabled()
    assert "--extra analyze" in dialog.model_status.text()


def test_only_one_app_instance_runs(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QLockFile

    from clean_chat.ui import app

    path = tmp_path / "store" / "app.lock"
    assert app.single_instance(path)  # 첫 실행
    other = QLockFile(str(path))  # 두 번째로 뜬 앱
    other.setStaleLockTime(0)
    assert not other.tryLock(0)
    app._instance_lock.unlock()
    assert other.tryLock(0)  # 앞의 앱이 끝나면 다시 실행할 수 있다
    other.unlock()


def test_built_app_refuses_interpreter_style_arguments():
    """설치 파일이 `-c ...` 로 다시 불려도(보조 프로세스) 앱 창을 띄우지 않는다."""
    from clean_chat import desktop

    assert desktop.unexpected_args(["--demo"]) == [] and desktop.unexpected_args(["-psn_0_12345", "--check"]) == []
    assert desktop.unexpected_args(["-B", "-c", "from multiprocessing.resource_tracker import main;main(5)"])


def test_capture_log_records_sizes_and_new_lines(tmp_path, monkeypatch):
    """실시간 판독 기록: 캡처 크기 · 걸린 시간 · 새 줄. 사용자 데이터 폴더에만 남긴다."""
    import logging

    pytest.importorskip("PySide6")
    pytest.importorskip("PIL")
    from PIL import Image

    from clean_chat.core.pipeline import Pipelines
    from clean_chat.core.schemas import Frame, OcrResult, RawLine, Region
    from clean_chat.ui import app
    from helpers import fixture_modules

    logger = logging.getLogger("clean_chat.capture")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(settings, "store_dir", tmp_path)
    app.capture_log()
    line = RawLine(id="r1", ts=0, source="ocr", text="[전체] 얼음땡 (다리우스): 테스트 줄")
    pipes = Pipelines(fixture_modules(ocr=lambda frame: OcrResult(frame_id=frame.id, lines=[line])))
    with Image.new("RGB", (822, 320)) as image:
        frame = Frame(id="0-a", ts=0, image_path="", region=Region(x=0, y=0, w=822, h=320), image=image)
        assert pipes.incoming.read_frame(frame) == [line]
        assert pipes.incoming.read_frame(frame) == []
    for handler in logger.handlers:
        handler.close()
    text = (tmp_path / "logs" / "capture.log").read_text(encoding="utf-8")
    assert "캡처 822x320" in text and "읽은 줄 1 · 새 줄 1" in text and "+ [전체] 얼음땡 (다리우스): 테스트 줄" in text
    assert "읽은 줄 1 · 새 줄 0" in text


def test_model_download_turns_off_terminal_progress_bars(monkeypatch):
    """준비 화면이 진행률을 따로 보여 준다. Hugging Face 진행 막대는 콘솔 없는 창 앱에서 쓰다 실패하므로 끈다."""
    pytest.importorskip("huggingface_hub")
    from huggingface_hub.utils import are_progress_bars_disabled, enable_progress_bars

    from clean_chat.modules.analyze import weights

    calls = []
    monkeypatch.setattr(setup, "missing_models", lambda: ["classifier"])
    monkeypatch.setattr(weights, "download", lambda names: calls.append((names, are_progress_bars_disabled())))
    monkeypatch.setattr(setup, "remove_unused_weights", lambda: [])
    try:
        setup.download_models()
    finally:
        enable_progress_bars()
    assert calls == [(["classifier"], True)]
