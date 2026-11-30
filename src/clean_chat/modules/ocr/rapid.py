"""기본 OCR: RapidOCR + PP-OCRv5 한국어 mobile, CPU ONNX Runtime."""

from threading import Lock

from clean_chat.core.config import STORE


class RapidOcr:
    """최초 추론 시 모델을 Git 제외 캐시에 자동 다운로드한다."""

    def __init__(self) -> None:
        from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

        # 개발 중에는 레포의 .clean-chat/rapidocr, 설치한 앱에서는 사용자 데이터 폴더 (앱 묶음 안에 쓰지 않는다)
        root = STORE / "rapidocr"
        self._reader = RapidOCR(
            params={
                "Global.model_root_dir": str(root),
                "Global.log_level": "error",
                "Global.use_cls": False,
                "Det.engine_type": EngineType.ONNXRUNTIME,
                "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.model_type": ModelType.MOBILE,
                "Rec.engine_type": EngineType.ONNXRUNTIME,
                "Rec.lang_type": LangRec.KOREAN,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.MOBILE,
                "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )
        self._lock = Lock()

    def _detect(self, rgb):
        with self._lock:
            result = self._reader(rgb[:, :, ::-1].copy())
        print(f"OCR 응답시간: {result.elapse:.3f}초", flush=True)
        return [] if result.txts is None else list(zip(result.boxes, result.txts, result.scores, strict=True))

    def read(self, image: object) -> list[tuple[str, float]]:
        import numpy as np

        from .layout import group_rows

        return group_rows(self._detect(np.asarray(image.convert("RGB"))))

    def read_colored(self, image):
        import numpy as np

        from clean_chat.core.chat_colors import ColoredText

        from .colors import read_colors
        from .layout import row_parts

        rgb = np.asarray(image)
        rows = row_parts(self._detect(rgb))
        return [
            (ColoredText.join([read_colors(rgb, box, text) for box, text, _ in row]), min(score for _, _, score in row))
            for row in rows
        ]
