"""Tiny native TextureMesh mask-label regression, independent of reconstruction.

Creates only synthetic cameras, RGB pixels, and a four-face mesh in a NEW folder.
The observed atlas colors are sampled through the real exported OBJ corner UVs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import time
import zlib


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def png(path, width, height, channels, pixels):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    raw = b''.join(b'\0' + pixels[y * width * channels:(y + 1) * width * channels] for y in range(height))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2 if channels == 3 else 0, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def read_png(path):
    data = Path(path).read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    at, compressed = 8, b''
    while at < len(data):
        size = struct.unpack('>I', data[at:at + 4])[0]
        kind, payload = data[at + 4:at + 8], data[at + 8:at + 8 + size]
        if kind == b'IHDR':
            width, height, bits, color, comp, filt, interlace = struct.unpack('>IIBBBBB', payload)
            assert bits == 8 and color in (0, 2, 6) and interlace == 0
            channels = {0: 1, 2: 3, 6: 4}[color]
        if kind == b'IDAT':
            compressed += payload
        at += size + 12
    raw, rows, previous, at = zlib.decompress(compressed), [], bytearray(width * channels), 0
    for _ in range(height):
        mode = raw[at]
        row = bytearray(raw[at + 1:at + 1 + width * channels])
        at += 1 + width * channels
        for i in range(len(row)):
            a, b, c = row[i-channels] if i >= channels else 0, previous[i], previous[i-channels] if i >= channels else 0
            if mode == 1:
                delta = a
            elif mode == 2:
                delta = b
            elif mode == 3:
                delta = (a + b) // 2
            elif mode == 4:
                p = a + b - c
                distances = (abs(p-a), abs(p-b), abs(p-c))
                delta = (a, b, c)[distances.index(min(distances))]
            else:
                assert mode == 0
                delta = 0
            row[i] = (row[i] + delta) & 255
        rows.append(row)
        previous = row
    return width, height, channels, rows


def fixture(root, ignore_label, omit_mask):
    (root / 'input/images').mkdir(parents=True)
    sparse = root / 'input/sparse'
    sparse.mkdir()
    pixels = bytearray()
    for y in range(128):
        for x in range(128):
            # Pure black is surrounded by useful gradient pixels within the
            # retained patch, so a zero-gradient quality heuristic is not the test.
            if x < 64:
                color = (0, 0, 0) if 23 <= x <= 44 and 53 <= y <= 74 else (20 + (x*7+y*11) % 180,) * 3
            else:
                color = (255, (x*13+y*9) % 25, 0)
            pixels.extend(color)
    mask = bytes((255-ignore_label) if x < 64 else ignore_label for y in range(128) for x in range(128))
    for name in ('view_a', 'view_b'):
        png(root / 'input/images' / (name + '.png'), 128, 128, 3, pixels)
        if not omit_mask or name != 'view_b':
            png(root / 'input/images' / (name + '.mask.png'), 128, 128, 1, mask)
    (sparse / 'cameras.txt').write_text('1 PINHOLE 128 128 100 100 64 64\n', encoding='utf8')
    (sparse / 'images.txt').write_text('1 1 0 0 0 0 0 0 1 view_a.png\n32 64 1 96 64 2\n2 1 0 0 0 0 0 0 1 view_b.png\n32 64 1 96 64 2\n', encoding='utf8')
    (sparse / 'points3D.txt').write_text('1 -0.64 0 2 0 0 0 0 1 0 2 0\n2 0.64 0 2 255 0 0 0 1 1 2 1\n', encoding='utf8')
    vertices = []
    for left, right in ((16, 48), (80, 112)):
        for x, y in ((left, 48), (right, 48), (right, 80), (left, 80)):
            vertices.append(((x - 63.5) * .02, (y - 63.5) * .02, 2))
    lines = ['ply', 'format ascii 1.0', 'element vertex 8', 'property float x', 'property float y', 'property float z', 'element face 4', 'property list uchar int vertex_indices', 'end_header']
    lines += [' '.join(map(str, v)) for v in vertices]
    lines += ['3 0 2 1', '3 0 3 2', '3 4 6 5', '3 4 7 6']
    (root / 'patches.ply').write_text('\n'.join(lines) + '\n', encoding='ascii')


def sample_obj(path):
    vertices, uv, faces, maps = [], [], [], {}
    material = None
    for line in path.read_text().splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == 'mtllib':
            current = None
            for mline in (path.parent / p[1]).read_text().splitlines():
                m = mline.split()
                if m and m[0] == 'newmtl': current = m[1]
                if m and m[0] == 'map_Kd': maps[current] = path.parent / m[1]
        elif p[0] == 'v': vertices.append(tuple(map(float, p[1:4])))
        elif p[0] == 'vt': uv.append(tuple(map(float, p[1:3])))
        elif p[0] == 'usemtl': material = p[1]
        elif p[0] == 'f': faces.append((material, [tuple(int(n) if n else 0 for n in c.split('/')) for c in p[1:]]))
    images = {}
    for material, image_path in maps.items():
        if image_path.suffix.lower() == '.png':
            images[material] = read_png(image_path)
        else:
            decoded = subprocess.run(['pwsh', '-NoProfile', '-File', str(Path(__file__).with_name('photo_mask_decode_3c.ps1').resolve()), '-Image', str(image_path.resolve())], capture_output=True, text=True, check=True)
            data = json.loads(decoded.stdout)
            images[material] = data['width'], data['height'], 3, [bytes(row) for row in data['rows']]
    result = []
    for material, corners in faces:
        center = [sum(vertices[c[0]-1][k] for c in corners)/len(corners) for k in range(3)]
        tex = [sum(uv[c[1]-1][k] for c in corners)/len(corners) for k in range(2)]
        w, h, channels, rows = images[material]
        x, y = min(w-1, max(0, int(tex[0]*w))), min(h-1, max(0, int((1-tex[1])*h)))
        result.append({'center': center, 'uv': tex, 'rgb': list(rows[y][x*channels:x*channels+3]), 'texture': maps[material].name})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expect', choices=['prepatch_defect', 'corrected', 'missing_rejected'], required=True)
    parser.add_argument('--ignore-label', choices=[0,255], type=int, default=0)
    parser.add_argument('--omit-mask', action='store_true')
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    fixture(root, args.ignore_label, args.omit_mask)
    commands = []
    def run(tool, name, arguments):
        command = [str((args.bin / (tool + '.exe')).resolve()), *arguments]
        start = time.monotonic()
        with (root / (name + '.log')).open('wb') as log:
            result = subprocess.run(command, cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=120)
        commands.append({'tool': tool, 'executable_sha256': sha(command[0]), 'argv': command, 'exit_code': result.returncode, 'seconds': time.monotonic()-start})
        return result.returncode
    assert run('InterfaceCOLMAP', 'import', ['-i', str(root/'input'), '-o', str(root/'scene.mvs'), '--binary', '0', '--archive-type', '-1', '--max-threads', '1']) == 0
    code = run('TextureMesh', 'texture', ['-i', str(root/'scene.mvs'), '-m', str(root/'patches.ply'), '-o', str(root/'textured.obj'), '--export-type', 'obj', '--ignore-mask-label', str(args.ignore_label), '--global-seam-leveling', '0', '--local-seam-leveling', '0', '--sharpness-weight', '0', '--outlier-threshold', '0', '--min-resolution', '128', '--close-holes', '0', '--max-threads', '1', '--empty-color', '16711935', '--max-texture-size', '512'])
    samples = sample_obj(root / 'textured.obj') if code == 0 else []
    left = [s['rgb'] for s in samples if s['center'][0] < 0]
    right = [s['rgb'] for s in samples if s['center'][0] > 0]
    black_retained = bool(left) and all(max(p) <= 10 for p in left)
    red_excluded = bool(right) and all(max(abs(p[i]-[255, 0, 255][i]) for i in range(3)) <= 10 for p in right)
    observed_defect = bool(left and right) and not black_retained and any(p[0] > 230 and p[1] < 40 and p[2] < 15 for p in right)
    passed = (code == 1 and not (root/'textured.obj').exists()) if args.expect == 'missing_rejected' else code == 0 and ((black_retained and red_excluded) if args.expect == 'corrected' else observed_defect)
    report = {'schema_version': 1, 'status': 'passed' if passed else 'failed', 'expectation': args.expect, 'ignore_label': args.ignore_label, 'missing_mask': args.omit_mask, 'commands': commands, 'samples': samples, 'true_black_retained': black_retained, 'excluded_red_not_used': red_excluded, 'observed_old_label_defect': observed_defect, 'scope': 'analytic TextureMesh only; no SfM/depth or dataset qualification', 'files': {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}}
    (root / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'status': report['status'], 'report': str(root/'report.json'), 'samples': samples}))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
