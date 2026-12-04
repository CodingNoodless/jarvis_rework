"""The connected WASAPI audio devices, re-scanned on every call (PortAudio caches the device
list at initialisation, so a headset that connects later is invisible without a re-init)."""

from __future__ import annotations

from launcher.profiles import Device


def scan() -> list[Device]:
    import sounddevice as sd

    sd._terminate()  # pyright: ignore[reportPrivateUsage]  # re-read the device list
    sd._initialize()  # pyright: ignore[reportPrivateUsage]
    apis = sd.query_hostapis()
    out: list[Device] = []
    for d in sd.query_devices():
        if "WASAPI" not in str(apis[d["hostapi"]]["name"]):  # pyright: ignore[reportIndexIssue, reportArgumentType, reportCallIssue]
            continue
        out.append(
            Device(str(d["name"]), d["max_input_channels"] > 0, d["max_output_channels"] > 0)  # pyright: ignore[reportIndexIssue, reportArgumentType, reportCallIssue, reportOperatorIssue]
        )
    return out
