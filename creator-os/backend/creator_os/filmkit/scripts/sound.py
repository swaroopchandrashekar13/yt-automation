"""Original music and ambience beds, made on this machine by FFmpeg's own signal generators.

Nothing is downloaded, sampled or imitated: every bed is a few sine tones and filtered noise written out as a formula,
so it is original audio produced by this kit and free to use in any film made with it. A bed from a file is the
owner's choice and must name a source whose credit states its licence.
"""
from __future__ import annotations

import random

STYLES = ('none', 'drone', 'pulse', 'room', 'tension')
ROOTS = [41.2, 43.65, 46.25, 49.0, 51.91, 55.0]  # E1 to A1: low enough to sit under a voice


def _drone(root: float, minor: bool) -> str:
    third = root * (1.189 if minor else 1.26)
    fifth = root * 1.498
    swell = '(0.65+0.35*sin(2*PI*t/23))'
    return (f'{swell}*(0.30*sin(2*PI*{root*2:.3f}*t)+0.16*sin(2*PI*{fifth*2:.3f}*t+1)'
            f'+0.10*sin(2*PI*{third*4:.3f}*t+2)*(0.5+0.5*sin(2*PI*t/11))+0.05*sin(2*PI*{root*8:.3f}*t+0.4))')


def _pulse(root: float, bpm: float) -> str:
    beat = 60 / bpm
    return (f'0.42*exp(-mod(t,{beat:.4f})*9)*sin(2*PI*{root*1.5:.3f}*t)'
            f'+0.22*exp(-mod(t+{beat/2:.4f},{beat:.4f})*14)*sin(2*PI*{root*3:.3f}*t)')


def _tension(root: float) -> str:
    # two close tones beat against each other and the beat slowly quickens
    return (f'(0.6+0.4*sin(2*PI*t/17))*(0.22*sin(2*PI*{root*2:.3f}*t)+0.22*sin(2*PI*{root*2*1.059:.3f}*t)'
            f'+0.08*sin(2*PI*{root*6:.3f}*t)*(0.5+0.5*sin(2*PI*(0.2+t/400)*t)))')


def bed_graph(style: str, seconds: float, seed: int = 7) -> tuple[list[str], str]:
    """FFmpeg input arguments and a filter that yields [bed], a mono 24 kHz bed of `seconds`."""
    if style not in STYLES or style == 'none':
        raise ValueError(f'Unknown bed style {style}')
    rng = random.Random(seed)
    root = rng.choice(ROOTS)
    minor = rng.random() < .7
    dur = f'{seconds + 1:.3f}'
    args, parts = [], []

    def tone(expr: str) -> None:
        args.extend(['-f', 'lavfi', '-i', f"aevalsrc='{expr}':s=24000:d={dur}"])
        parts.append(len(parts))

    def noise(color: str, amp: float, low: int) -> None:
        args.extend(['-f', 'lavfi', '-i', f'anoisesrc=d={dur}:c={color}:r=24000:a={amp}:s={seed}'])
        parts.append((len(parts), low))

    if style in ('drone', 'pulse', 'tension'):
        tone(_drone(root, minor) if style != 'tension' else _tension(root))
    if style == 'pulse':
        tone(_pulse(root, rng.choice([64, 68, 72])))
    noise('brown', .5 if style == 'room' else .25, 380 if style == 'room' else 260)
    chains, labels = [], []
    for k, part in enumerate(parts):
        label = f'b{k}'
        if isinstance(part, tuple):
            idx, low = part
            chains.append(f'[{idx}:a]lowpass=f={low},highpass=f=30,volume={1.6 if style == "room" else .7}[{label}]')
        else:
            chains.append(f'[{part}:a]highpass=f=28,volume=1[{label}]')
        labels.append(f'[{label}]')
    fade_out = max(0.0, seconds - 2.5)
    chains.append(''.join(labels) + f'amix=inputs={len(labels)}:normalize=0,'
                  f'afade=t=in:d=1.5,afade=t=out:st={fade_out:.3f}:d=2.4,atrim=0:{seconds:.3f},'
                  'aformat=sample_fmts=s16:channel_layouts=mono[bed]')
    return args, ';'.join(chains)


def make_bed(run, style: str, seconds: float, out, seed: int = 7, file=None) -> None:
    """Write the bed as a mono 24 kHz WAV. `run` is studio.run (FFmpeg with safe defaults)."""
    if file is not None:
        run('-protocol_whitelist', 'file,pipe', '-stream_loop', '-1', '-i', file, '-t', f'{seconds:.3f}', '-vn',
            '-af', f'afade=t=in:d=1,afade=t=out:st={max(0.0, seconds - 2.5):.3f}:d=2.4', '-ar', '24000', '-ac', '1',
            '-c:a', 'pcm_s16le', '-y', out)
        return
    args, graph = bed_graph(style, seconds, seed)
    run(*args, '-filter_complex', graph, '-map', '[bed]', '-c:a', 'pcm_s16le', '-y', out)


def mix_graph(bed_db: float, clip_db: float, has_bed: bool, audible: bool = True) -> str:
    """Voice on top. Clip sound and the bed duck under the voice, then everything is levelled to about -14 LUFS."""
    voice = '[1:a]asplit=3[v][k1][k2]' if has_bed else '[1:a]asplit=2[v][k1]'
    parts = [voice,
             f'[2:a]volume={clip_db}dB[c];[c][k1]sidechaincompress=threshold=0.04:ratio=5:attack=15:release=350[cd]']
    inputs = '[v][cd]'
    if has_bed:
        parts.append(f'[3:a]volume={bed_db}dB[b];[b][k2]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=700[bd]')
        inputs += '[bd]'
    level = 'loudnorm=I=-14:TP=-1.5:LRA=9,' if audible else ''  # loudnorm can't level pure silence (a silent draft)
    parts.append(f'{inputs}amix=inputs={3 if has_bed else 2}:normalize=0:duration=first,{level}aresample=48000[mix]')
    return ';'.join(parts)
