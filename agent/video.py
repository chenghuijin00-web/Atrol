"""On-demand DXGI capture. Each binary message contains one Annex B access unit."""
import asyncio
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

from .displays import list_displays


def ffmpeg_path():
    if path := os.getenv("ATROL_FFMPEG"):
        return path
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        root = Path(__file__).resolve().parents[1] / "data/video-runtime/imageio_ffmpeg/binaries"
        return next((str(p) for p in root.glob("ffmpeg*.exe")), None) or shutil.which("ffmpeg")


def commands(exe, width, height, quality):
    limit, fps, rate = {"eco": (960, 15, "1200k"), "standard": (1280, 30, "3M"),
                        "hd": (1600, 30, "5M")}.get(quality, (1280, 30, "3M"))
    remote = quality.startswith("wan-")
    if remote:
        limit, fps, rate = {"wan-eco": (800, 20, "360k"), "wan-standard": (1152, 24, "660k"),
                            "wan-hd": (1600, 30, "1450k")}[quality]
    scale = min(1, limit / width, 1920 / height)
    w, h = (round(n * scale / 2) * 2 for n in (width, height))
    capture = f"ddagrab=output_idx=0:framerate={fps}:draw_mouse=1"
    cpu_scale = f"hwdownload,format=bgra,scale={w}:{h}:flags=fast_bilinear,format=nv12"
    for encoder, filters, options in [
        ("h264_qsv", f"hwmap=derive_device=qsv,vpp_qsv=w={w}:h={h}:format=nv12:async_depth=1",
         ["-preset", "veryfast", "-async_depth", "1"]),
        ("h264_nvenc", cpu_scale, ["-preset", "p2", "-tune", "ull", "-zerolatency", "1"]),
        ("h264_amf", cpu_scale, ["-usage", "ultralowlatency"]),
    ]:
        yield [exe, "-nostdin", "-loglevel", "error", "-filter_complex_threads", "1",
               "-filter_complex", capture + "," + filters,
               "-c:v", encoder, *options, "-bf", "0", "-g", str(fps // 2 if remote else fps), "-b:v", rate,
               *(["-maxrate", rate, "-bufsize", f"{int(rate[:-1]) // 6}k"] if remote else []),
               "-fps_mode", "passthrough", "-bsf:v", "h264_metadata=aud=insert",
               "-flush_packets", "1", "-f", "h264", "pipe:1"]


async def access_units(reader):
    # FFmpeg inserts one Access Unit Delimiter before every picture, including IDRs.
    pending = bytearray()
    while chunk := await reader.read(65536):
        pending.extend(chunk)
        while (end := pending.find(b"\x00\x00\x00\x01\x09", 5)) >= 0:
            yield bytes(pending[:end])
            del pending[:end]
        if len(pending) > 8 * 1024 * 1024:
            raise ValueError("oversized access unit")


async def sized_units(reader, sizes):
    """按复用前的包长度取完整画面，不再等下一帧的分隔符。"""
    while line := await sizes.readline():
        size = int(line)
        if not 0 < size <= 8 * 1024 * 1024:
            raise ValueError("invalid access unit size")
        yield await reader.readexactly(size)


def encoder_variants(exe, width, height, quality):
    for args in commands(exe, width, height, quality):
        # 老版 FFmpeg 可能缺少逐包统计选项，同一编码器先尝试原来的 AUD 读取方式再换显卡。
        sized = args.copy()
        sized[sized.index("-loglevel") + 1] = "quiet"
        sized[-1:-1] = ["-stats_mux_pre", "pipe:2", "-stats_mux_pre_fmt", "{size}"]
        yield sized, True
        yield args, False


async def stream_video(display, quality, send):
    # DXGI output zero on the default adapter is the primary monitor. Application
    # display IDs for secondary monitors are location-sorted, not DXGI indices.
    target = next((d for d in list_displays() if d.display_id == display and d.is_main), None)
    if not target or not (exe := ffmpeg_path()):
        return
    width, height = int(target.width_pt), int(target.height_pt)
    for args, sized in encoder_variants(exe, width, height, quality):
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE if sized else asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        started = False
        writer = None
        needs_key = True
        try:
            units = sized_units(proc.stdout, proc.stderr) if sized else access_units(proc.stdout)
            while True:
                data = await asyncio.wait_for(anext(units), 2 if started else 4)
                key = bool(re.search(rb"\x00\x00\x01[\x05\x25\x45\x65]", data))
                if not started:
                    if not key:
                        break
                    started = True
                    print(f"[Agent] DXGI {args[args.index('-c:v') + 1]} {quality}", flush=True)
                # Drain the pipe even if the uplink stalls. Delta pictures after a
                # skipped frame cannot be decoded until the next IDR.
                if writer is not None:
                    if not writer.done():
                        needs_key = True
                        continue
                    writer.result()
                if needs_key and not key:
                    continue
                needs_key = False
                writer = asyncio.create_task(send(struct.pack("!IHH?", display, width, height, key) + data))
        except (StopAsyncIteration, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError):
            if started:
                return
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            if writer is not None:
                writer.cancel()
                await asyncio.gather(writer, return_exceptions=True)
            await proc.communicate()
