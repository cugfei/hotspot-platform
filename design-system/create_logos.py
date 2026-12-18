#!/usr/bin/env python3
"""
Hot Content Bridge - Three Logo Variants
==========================================
Variant A: Geometric Radar (Tech-focused, Cool tones)
Variant B: Flame Pulse (Energy-focused, Warm tones)
Variant C: Flow Bridge (Connection-focused, Gradient)
"""

import math
from PIL import Image, ImageDraw, ImageFont
import os

OUTPUT_DIR = "/home/ceshi/testplatv1/design-system"
SIZE = 800  # Canvas size for high-res output

def create_gradient(draw, width, height, color_start, color_end, direction='vertical'):
    """Create a gradient background"""
    img = Image.new('RGB', (width, height), color_start)
    for i in range(height if direction == 'vertical' else width):
        ratio = i / (height if direction == 'vertical' else width)
        r = int(color_start[0] * (1 - ratio) + color_end[0] * ratio)
        g = int(color_start[1] * (1 - ratio) + color_end[1] * ratio)
        b = int(color_start[2] * (1 - ratio) + color_end[2] * ratio)
        if direction == 'vertical':
            draw.line([(0, i), (width, i)], fill=(r, g, b))
        else:
            draw.line([(i, 0), (i, height)], fill=(r, g, b))
    return img

def draw_circle_arc(draw, cx, cy, radius, start_angle, end_angle, fill, width=2):
    """Draw an arc segment"""
    bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
    draw.arc(bbox, start_angle, end_angle, fill=fill, width=width)

def draw_radial_line(draw, cx, cy, length, angle, fill, width=2):
    """Draw a line from center outward"""
    rad = math.radians(angle)
    x2 = cx + length * math.cos(rad)
    y2 = cy + length * math.sin(rad)
    draw.line([(cx, cy), (x2, y2)], fill=fill, width=width)

# =============================================================================
# VARIANT A: Geometric Radar (几何雷达风)
# =============================================================================
def create_variant_a():
    """Tech-focused logo with radar/circle aesthetics - cool cyan/blue tones"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2
    
    # Color palette - cool tech tones
    dark_bg = (26, 26, 46, 0)  # Transparent
    primary_cyan = (0, 212, 255, 255)
    secondary_blue = (65, 105, 225, 255)
    accent_purple = (138, 43, 226, 200)
    highlight = (255, 255, 255, 230)
    dim = (100, 149, 237, 120)
    
    # Outer glow effect (subtle)
    for r in range(320, 280, -5):
        alpha = int(15 * (320 - r) / 40)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=(0, 212, 255, alpha), width=2)
    
    # Main concentric circles (radar rings)
    radii = [260, 200, 140, 80]
    widths = [3, 4, 5, 3]
    colors = [(0, 212, 255, 80), (0, 212, 255, 120), (0, 212, 255, 180), (65, 105, 225, 220)]
    
    for r, w, c in zip(radii, widths, colors):
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=c, width=w)
    
    # Cross hairs (radar cross)
    cross_len = 270
    draw.line([(cx - cross_len, cy), (cx + cross_len, cy)], fill=(0, 212, 255, 60), width=1)
    draw.line([(cx, cy - cross_len), (cx, cy + cross_len)], fill=(0, 212, 255, 60), width=1)
    
    # Diagonal lines (45 degrees)
    diag_len = 190
    for angle in [45, 135, 225, 315]:
        rad = math.radians(angle)
        x1 = cx + diag_len * math.cos(rad)
        y1 = cy + diag_len * math.sin(rad)
        x2 = cx - diag_len * math.cos(rad)
        y2 = cy - diag_len * math.sin(rad)
        draw.line([(x1, y1), (x2, y2)], fill=(0, 212, 255, 40), width=1)
    
    # Radar sweep arc (dynamic element)
    sweep_angles = [(-30, 60), (120, 150), (240, 270)]
    for start, end in sweep_angles:
        draw.arc([cx-250, cy-250, cx+250, cy+250], start, end, 
                 fill=(0, 212, 255, 150), width=6)
    
    # Data nodes on rings (representing hot content points)
    node_positions = [
        (260, 0),      # Right
        (200, 45),     # Upper right
        (140, 120),    # Upper area
        (200, 135),    # Lower right
        (260, 180),    # Lower right far
        (140, 240),    # Lower left
        (200, 300),    # Left lower
        (200, 210),    # Left upper
    ]
    
    for r, angle in node_positions:
        rad = math.radians(angle)
        nx = cx + r * math.cos(rad)
        ny = cy + r * math.sin(rad)
        # Node glow
        draw.ellipse([nx-8, ny-8, nx+8, ny+8], fill=(0, 212, 255, 50))
        # Node core
        draw.ellipse([nx-4, ny-4, nx+4, ny+4], fill=primary_cyan)
        # Highlight
        draw.ellipse([nx-2, ny-2, nx+1, ny+1], fill=highlight)
    
    # Center hub (bridge/connection point)
    # Outer ring
    draw.ellipse([cx-35, cy-35, cx+35, cy+35], outline=primary_cyan, width=3)
    # Inner filled circle with gradient effect
    for r in range(28, 14, -2):
        alpha = int(200 + (28 - r) * 10)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(0, 150, 200, min(alpha, 255)))
    # Core bright center
    draw.ellipse([cx-12, cy-12, cx+12, cy+12], fill=(100, 220, 255, 255))
    draw.ellipse([cx-5, cy-5, cx+5, cy+5], fill=highlight)
    
    # Connection lines from center to some nodes (data flow)
    connections = [(200, 45), (140, 240), (260, 0)]
    for r, angle in connections:
        rad = math.radians(angle)
        ex = cx + r * math.cos(rad)
        ey = cy + r * math.sin(rad)
        draw.line([(cx, cy), (ex, ey)], fill=(0, 212, 255, 80), width=1)
    
    # Subtle outer tech ring segments
    for i in range(0, 360, 30):
        start = i
        end = i + 15
        draw.arc([cx-290, cy-290, cx+290, cy+290], start, end,
                 fill=(138, 43, 226, 60), width=2)
    
    return img

# =============================================================================
# VARIANT B: Flame Pulse (火焰脉冲风)
# =============================================================================
def create_variant_b():
    """Energy-focused logo with flame aesthetics - warm orange/red tones"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2 + 20  # Slightly lower for flame balance
    
    # Color palette - warm flame tones
    deep_red = (180, 30, 20, 255)
    orange = (255, 107, 53, 255)
    amber = (255, 179, 71, 255)
    yellow = (255, 223, 128, 255)
    white_hot = (255, 250, 240, 255)
    glow_orange = (255, 107, 53, 60)
    
    # Background glow (large subtle circle)
    for r in range(300, 200, -8):
        alpha = int(20 * (300 - r) / 100)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(255, 107, 53, alpha))
    
    # Main flame shape - using multiple overlapping ellipses and polygons
    # Central flame body (largest)
    flame_points_main = [
        (cx, cy - 280),      # Tip
        (cx + 80, cy - 180),
        (cx + 120, cy - 80),
        (cx + 100, cy + 20),
        (cx + 60, cy + 100),
        (cx, cy + 130),       # Base center
        (cx - 60, cy + 100),
        (cx - 100, cy + 20),
        (cx - 120, cy - 80),
        (cx - 80, cy - 180),
    ]
    draw.polygon(flame_points_main, fill=(255, 107, 53, 200))
    
    # Inner brighter flame
    flame_points_inner = [
        (cx, cy - 220),
        (cx + 50, cy - 140),
        (cx + 80, cy - 60),
        (cx + 60, cy + 20),
        (cx + 30, cy + 80),
        (cx, cy + 100),
        (cx - 30, cy + 80),
        (cx - 60, cy + 20),
        (cx - 80, cy - 60),
        (cx - 50, cy - 140),
    ]
    draw.polygon(flame_points_inner, fill=(255, 179, 71, 220))
    
    # Core hottest part
    flame_points_core = [
        (cx, cy - 160),
        (cx + 30, cy - 100),
        (cx + 50, cy - 40),
        (cx + 35, cy + 20),
        (cx + 15, cy + 60),
        (cx, cy + 75),
        (cx - 15, cy + 60),
        (cx - 35, cy + 20),
        (cx - 50, cy - 40),
        (cx - 30, cy - 100),
    ]
    draw.polygon(flame_points_core, fill=(255, 223, 128, 240))
    
    # White-hot center
    draw.ellipse([cx-25, cy-60, cx+25, cy+20], fill=white_hot)
    
    # Side flame tongues (left)
    flame_left = [
        (cx - 70, cy + 80),
        (cx - 110, cy),
        (cx - 130, cy - 70),
        (cx - 120, cy - 120),
        (cx - 90, cy - 60),
        (cx - 70, cy - 20),
        (cx - 60, cy + 40),
    ]
    draw.polygon(flame_left, fill=(255, 107, 53, 180))
    
    # Side flame tongue (right)
    flame_right = [
        (cx + 70, cy + 80),
        (cx + 110, cy + 20),
        (cx + 130, cy - 40),
        (cx + 120, cy - 90),
        (cx + 95, cy - 50),
        (cx + 75, cy - 10),
        (cx + 65, cy + 40),
    ]
    draw.polygon(flame_right, fill=(255, 107, 53, 170))
    
    # Small accent flames
    # Left small
    draw.ellipse([cx-140, cy-100, cx-110, cy-50], fill=(255, 179, 71, 150))
    # Right small  
    draw.ellipse([cx+115, cy-80, cx+145, cy-30], fill=(255, 179, 71, 140))
    
    # Heat waves / energy rings around flame
    for r in range(180, 140, -20):
        alpha = int(40 * (180 - r) / 40)
        draw.ellipse([cx-r, cy-20, cx+r, cy+180], outline=(255, 107, 53, alpha), width=2)
    
    # Spark particles
    sparks = [
        (cx - 40, cy - 250, 4),
        (cx + 35, cy - 230, 3),
        (cx - 60, cy - 190, 3),
        (cx + 70, cy - 170, 4),
        (cx - 100, cy - 130, 2),
        (cx + 110, cy - 110, 3),
        (cx - 30, cy - 280, 2),
        (cx + 20, cy - 260, 2),
    ]
    for sx, sy, sr in sparks:
        draw.ellipse([sx-sr, sy-sr, sx+sr, sy+sr], fill=(255, 223, 128, 200))
    
    # Bottom base glow (grounding the flame)
    for r in range(80, 40, -5):
        alpha = int(60 * (80 - r) / 40)
        draw.ellipse([cx-r*2, cy+120-r//2, cx+r*2, cy+120+r//2], fill=(255, 107, 53, alpha))
    
    return img

# =============================================================================
# VARIANT C: Flow Bridge (流动桥接风)
# =============================================================================
def create_variant_c():
    """Connection-focused logo with network/flow aesthetics - gradient tones"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2
    
    # Color palette - gradient from cool to warm
    cool_blue = (26, 82, 140, 255)
    cyan = (0, 180, 216, 255)
    teal = (0, 168, 168, 255)
    warm_orange = (230, 126, 34, 255)
    coral = (255, 107, 107, 255)
    
    # Background subtle radial gradient
    for r in range(350, 200, -10):
        ratio = (350 - r) / 150
        red = int(26 + (255 - 26) * ratio * 0.15)
        green = int(82 + (107 - 82) * ratio * 0.15)
        blue = int(140 + (107 - 140) * ratio * 0.15)
        alpha = int(20 * (350 - r) / 150)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(red, green, blue, alpha))
    
    # Main flow lines (curved paths representing data flow)
    # These create a bridge-like structure with flowing curves
    
    # Left to center flow (cool tones)
    flow_points_left = []
    for i in range(20):
        t = i / 19
        x = cx - 250 + t * 200
        y = cy + 80 * math.sin(t * math.pi) - 40 * t
        flow_points_left.append((x, y))
    
    for i in range(len(flow_points_left) - 1):
        ratio = i / len(flow_points_left)
        r = int(cool_blue[0] + (cyan[0] - cool_blue[0]) * ratio)
        g = int(cool_blue[1] + (cyan[1] - cool_blue[1]) * ratio)
        b = int(cool_blue[2] + (cyan[2] - cool_blue[2]) * ratio)
        draw.line([flow_points_left[i], flow_points_left[i+1]], fill=(r, g, b, 200), width=6)
    
    # Right to center flow (warm tones)
    flow_points_right = []
    for i in range(20):
        t = i / 19
        x = cx + 250 - t * 200
        y = cy - 80 * math.sin(t * math.pi) + 40 * t
        flow_points_right.append((x, y))
    
    for i in range(len(flow_points_right) - 1):
        ratio = i / len(flow_points_right)
        r = int(warm_orange[0] + (coral[0] - warm_orange[0]) * ratio)
        g = int(warm_orange[1] + (coral[1] - warm_orange[1]) * ratio)
        b = int(warm_orange[2] + (coral[2] - warm_orange[2]) * ratio)
        draw.line([flow_points_right[i], flow_points_right[i+1]], fill=(r, g, b, 200), width=6)
    
    # Top flow (convergence)
    flow_top = []
    for i in range(15):
        t = i / 14
        x = cx - 100 + t * 200
        y = cy - 150 + 60 * math.sin(t * math.pi)
        flow_top.append((x, y))
    
    for i in range(len(flow_top) - 1):
        draw.line([flow_top[i], flow_top[i+1]], fill=(0, 168, 168, 180), width=4)
    
    # Bottom flow (divergence)
    flow_bottom = []
    for i in range(15):
        t = i / 14
        x = cx - 120 + t * 240
        y = cy + 120 - 50 * math.sin(t * math.pi)
        flow_bottom.append((x, y))
    
    for i in range(len(flow_bottom) - 1):
        draw.line([flow_bottom[i], flow_bottom[i+1]], fill=(0, 180, 216, 160), width=4)
    
    # Network nodes (connection points)
    nodes = [
        (cx - 250, cy + 35, 18, cool_blue),      # Left source (cool)
        (cx - 150, cy + 55, 14, cool_blue),      # Left mid 1
        (cx - 80, cy + 25, 12, cyan),            # Left mid 2
        (cx + 250, cy - 35, 18, warm_orange),   # Right source (warm)
        (cx + 150, cy - 55, 14, warm_orange),   # Right mid 1
        (cx + 80, cy - 25, 12, coral),           # Right mid 2
        (cx, cy - 90, 16, teal),                 # Top node
        (cx, cy + 95, 16, cyan),                 # Bottom node
        (cx, cy, 24, (100, 200, 255, 255)),     # Center hub (bright)
    ]
    
    for nx, ny, nr, color in nodes:
        # Node glow
        draw.ellipse([nx-nr*2, ny-nr*2, nx+nr*2, ny+nr*2], fill=(*color[:3], 40))
        # Node body
        draw.ellipse([nx-nr, ny-nr, nx+nr, ny+nr], fill=color)
        # Node highlight
        draw.ellipse([nx-nr//2, ny-nr//2, nx+nr//3, ny+nr//3], fill=(255, 255, 255, 150))
    
    # Connecting lines between nearby nodes (subtle)
    connections = [
        ((cx - 250, cy + 35), (cx - 150, cy + 55)),
        ((cx - 150, cy + 55), (cx - 80, cy + 25)),
        ((cx - 80, cy + 25), (cx, cy)),
        ((cx + 250, cy - 35), (cx + 150, cy - 55)),
        ((cx + 150, cy - 55), (cx + 80, cy - 25)),
        ((cx + 80, cy - 25), (cx, cy)),
        ((cx, cy - 90), (cx, cy)),
        ((cx, cy), (cx, cy + 95)),
    ]
    
    for (x1, y1), (x2, y2) in connections:
        draw.line([(x1, y1), (x2, y2)], fill=(255, 255, 255, 50), width=2)
    
    # Orbital ring around center (represents continuous monitoring)
    for angle in range(0, 360, 2):
        rad = math.radians(angle)
        r = 60 + 8 * math.sin(angle * 3)
        ox = cx + r * math.cos(rad)
        oy = cy + r * math.sin(rad)
        alpha = int(80 + 40 * math.sin(angle * 2))
        draw.ellipse([ox-2, oy-2, ox+2, oy+2], fill=(0, 212, 255, alpha))
    
    # Data particles flowing along paths
    particles = [
        (cx - 180, cy + 48, 4, (100, 180, 255, 200)),
        (cx + 180, cy - 48, 4, (255, 150, 100, 200)),
        (cx - 40, cy - 110, 3, (0, 200, 200, 180)),
        (cx + 50, cy + 105, 3, (0, 190, 220, 180)),
    ]
    
    for px, py, pr, color in particles:
        draw.ellipse([px-pr, py-pr, px+pr, py+pr], fill=color)
        draw.ellipse([px-pr//2, py-pr//2, px+pr//3, py+pr//3], fill=(255, 255, 255, 180))
    
    return img


# =============================================================================
# MAIN EXECUTION
# =============================================================================
if __name__ == "__main__":
    print("Creating Hot Content Bridge Logos...")
    print("=" * 50)
    
    # Create Variant A: Geometric Radar
    print("\n[1/3] Creating Variant A: Geometric Radar...")
    logo_a = create_variant_a()
    path_a = os.path.join(OUTPUT_DIR, "hot_content_logo_a_geometric_radar.png")
    logo_a.save(path_a, 'PNG', quality=95)
    print(f"    Saved: {path_a}")
    
    # Create Variant B: Flame Pulse
    print("\n[2/3] Creating Variant B: Flame Pulse...")
    logo_b = create_variant_b()
    path_b = os.path.join(OUTPUT_DIR, "hot_content_logo_b_flame_pulse.png")
    logo_b.save(path_b, 'PNG', quality=95)
    print(f"    Saved: {path_b}")
    
    # Create Variant C: Flow Bridge
    print("\n[3/3] Creating Variant C: Flow Bridge...")
    logo_c = create_variant_c()
    path_c = os.path.join(OUTPUT_DIR, "hot_content_logo_c_flow_bridge.png")
    logo_c.save(path_c, 'PNG', quality=95)
    print(f"    Saved: {path_c}")
    
    print("\n" + "=" * 50)
    print("All logos created successfully!")
    print(f"\nOutput directory: {OUTPUT_DIR}")
    print("Files:")
    print(f"  - {os.path.basename(path_a)} (Geometric Radar - Tech)")
    print(f"  - {os.path.basename(path_b)} (Flame Pulse - Energy)")
    print(f"  - {os.path.basename(path_c)} (Flow Bridge - Connection)")
