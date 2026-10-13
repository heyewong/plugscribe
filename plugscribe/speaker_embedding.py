"""Isolated worker for the pinned sherpa-onnx speaker embedding C API."""
from __future__ import annotations

import array
import ctypes as c
import json
import sys
import wave


class ExtractorConfig(c.Structure):
    _fields_ = [("model", c.c_char_p), ("num_threads", c.c_int32),
                ("debug", c.c_int32), ("provider", c.c_char_p)]


def extract(library: str, model: str, wav: str, intervals: dict) -> dict:
    lib = c.CDLL(library)
    signatures = {
        "CreateSpeakerEmbeddingExtractor": ([c.POINTER(ExtractorConfig)], c.c_void_p),
        "DestroySpeakerEmbeddingExtractor": ([c.c_void_p], None),
        "SpeakerEmbeddingExtractorDim": ([c.c_void_p], c.c_int32),
        "SpeakerEmbeddingExtractorCreateStream": ([c.c_void_p], c.c_void_p),
        "DestroyOnlineStream": ([c.c_void_p], None),
        "OnlineStreamAcceptWaveform": ([c.c_void_p, c.c_int32, c.POINTER(c.c_float), c.c_int32], None),
        "OnlineStreamInputFinished": ([c.c_void_p], None),
        "SpeakerEmbeddingExtractorIsReady": ([c.c_void_p, c.c_void_p], c.c_int32),
        "SpeakerEmbeddingExtractorComputeEmbedding": ([c.c_void_p, c.c_void_p], c.POINTER(c.c_float)),
        "SpeakerEmbeddingExtractorDestroyEmbedding": ([c.POINTER(c.c_float)], None),
    }
    functions = {}
    for name, (args, result) in signatures.items():
        fn = getattr(lib, "SherpaOnnx" + name)
        fn.argtypes, fn.restype = args, result
        functions[name] = fn
    config = ExtractorConfig(model.encode(), 2, 0, b"cpu")
    ex = functions["CreateSpeakerEmbeddingExtractor"](c.byref(config))
    if not ex:
        raise RuntimeError("无法加载声纹模型")
    result = {}
    try:
        dim = functions["SpeakerEmbeddingExtractorDim"](ex)
        with wave.open(wav, "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
                raise ValueError("声纹输入需要 16 kHz 单声道 PCM16")
            for label, windows in intervals.items():
                vectors = []
                for start, end in windows:
                    audio.setpos(int(start * 16000))
                    pcm = array.array("h", audio.readframes(int((end - start) * 16000)))
                    if sys.byteorder != "little":
                        pcm.byteswap()
                    samples = (c.c_float * len(pcm))(*(sample / 32768 for sample in pcm))
                    stream = functions["SpeakerEmbeddingExtractorCreateStream"](ex)
                    if not stream:
                        raise RuntimeError("无法创建声纹输入")
                    try:
                        functions["OnlineStreamAcceptWaveform"](stream, 16000, samples, len(pcm))
                        functions["OnlineStreamInputFinished"](stream)
                        if not functions["SpeakerEmbeddingExtractorIsReady"](ex, stream):
                            continue
                        vector = functions["SpeakerEmbeddingExtractorComputeEmbedding"](ex, stream)
                        if vector:
                            try:
                                vectors.append([vector[i] for i in range(dim)])
                            finally:
                                functions["SpeakerEmbeddingExtractorDestroyEmbedding"](vector)
                    finally:
                        functions["DestroyOnlineStream"](stream)
                result[label] = vectors
    finally:
        functions["DestroySpeakerEmbeddingExtractor"](ex)
    return result


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4]))))
