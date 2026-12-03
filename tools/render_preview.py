#!/usr/bin/env python3
"""Convert the actual LVGL host renders to PNG; these are synthetic states."""
from pathlib import Path
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1] / 'build/preview'
for path in root.glob('*.ppm'):
    with Image.open(path) as frame:
        frame.save(path.with_suffix('.png'))

states = ('whale-ready', 'whale-maid-ready', 'claude-ready', 'chatgpt-ready', 'hakimi-ready',
          'whale-blink', 'whale-maid-listening', 'chatgpt-settings', 'hakimi-settings', 'whale-setup')
columns = 5
sheet = Image.new('RGB', (260 * columns, 760), '#f0f3f2')
draw = ImageDraw.Draw(sheet)
for index, name in enumerate(states):
    x, y = 16 + (index % columns) * 260, 16 + (index // columns) * 372
    draw.text((x, y), name, fill='#173e3a')
    with Image.open(root / f'{name}.png') as frame:
        sheet.paste(frame, (x, y + 24))
sheet.save(root / 'overview.png')
animation = [Image.open(root / f'thinking-animation-{index:02}.png').convert('RGB') for index in range(32)]
animation[0].save(root / 'thinking-animation.gif', save_all=True, append_images=animation[1:], duration=100, loop=0)
for frame in animation:
    frame.close()
print(root / 'overview.png')
