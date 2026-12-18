#!/usr/bin/env python3
"""
Hot Content Bridge - Simple & Intuitive Logo Variants (v2)
==========================================================
Simpler designs with text elements for clear "hot/news" meaning.

Variant A: HOT + Flame (Direct, Bold)
Variant B: HC Monogram + Pulse (Brand-focused)
Variant C: NEWS + Heat Indicator (Conceptual)
"""

import math
from PIL import Image, ImageDraw, ImageFont
import os

OUTPUT_DIR = "/home/ceshi/testplatv1/design-system"
SIZE = 800

def get_font(size, bold=False):
    """Get font, fallback to default if custom not available"""
    font_paths = [
        f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf",
        f"/usr/share/fonts/truetype/liberation/LiberationSans{'-Bold' if bold else ''}.ttf",
        f"/usr/share/fonts/truetype/freefont/FreeSans{'-Bold' if bold else ''}.ttf",
        "/usr/share/fonts/TTF/Roboto-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in font_paths:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except:
                continue
    return ImageFont.load_default()


# =============================================================================
# VARIANT A: HOT + Flame (简洁直接风)
# =============================================================================
def create_variant_a():
    """Bold 'HOT' text with flame icon - direct and impactful"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2
    
    # Colors
    flame_orange = (255, 107, 53, 255)
    flame_red = (220, 50, 40, 255)
    flame_yellow = (255, 200, 50, 255)
    dark_bg = (30, 30, 45, 255)
    white = (255, 255, 255, 255)
    
    # Background rounded rectangle (subtle)
    draw.rounded_rectangle([150, 200, 650, 600], radius=30, fill=(35, 35, 55, 240))
    
    # Draw flame icon above text
    flame_cx, flame_cy = cx, 300
    
    # Flame shape - simple clean design
    flame_outer = [
        (flame_cx, flame_cy - 70),      # Tip
        (flame_cx + 35, flame_cy - 30),
        (flame_cx + 45, flame_cy + 20),
        (flame_cx + 25, flame_cy + 55),
        (flame_cx, flame_cy + 70),       # Base
        (flame_cx - 25, flame_cy + 55),
        (flame_cx - 45, flame_cy + 20),
        (flame_cx - 35, flame_cy - 30),
    ]
    draw.polygon(flame_outer, fill=flame_orange)
    
    # Inner brighter flame
    flame_inner = [
        (flame_cx, flame_cy - 45),
        (flame_cx + 18, flame_cy - 15),
        (flame_cx + 25, flame_cy + 15),
        (flame_cx + 12, flame_cy + 40),
        (flame_cx, flame_cy + 48),
        (flame_cx - 12, flame_cy + 40),
        (flame_cx - 25, flame_cy + 15),
        (flame_cx - 18, flame_cy - 15),
    ]
    draw.polygon(flame_inner, fill=flame_yellow)
    
    # White hot core
    draw.ellipse([flame_cx-10, flame_cy-5, flame_cx+10, flame_cy+25], fill=white)
    
    # Main "HOT" text
    font_large = get_font(140, bold=True)
    text = "HOT"
    bbox = draw.textbbox((0, 0), text, font=font_large)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw // 2
    ty = flame_cy + 100
    
    # Text shadow
    draw.text((tx + 3, ty + 3), text, font=font_large, fill=(0, 0, 0, 100))
    # Main text with gradient effect (orange to red)
    draw.text((tx, ty), text, font=font_large, fill=flame_orange)
    
    # Subtitle "CONTENT"
    font_small = get_font(48, bold=False)
    sub_text = "CONTENT"
    bbox2 = draw.textbbox((0, 0), sub_text, font=font_small)
    sw = bbox2[2] - bbox2[0]
    sx = cx - sw // 2
    sy = ty + th + 20
    draw.text((sx, sy), sub_text, font=font_small, fill=(180, 180, 200, 255))
    
    # Decorative underline
    line_y = sy + 65
    draw.line([(cx - 120, line_y), (cx + 120, line_y)], fill=flame_orange, width=3)
    # Center dot
    draw.ellipse([cx - 6, line_y - 6, cx + 6, line_y + 6], fill=flame_red)
    
    return img


# =============================================================================
# VARIANT B: HC Monogram + Pulse (品牌字母风)
# =============================================================================
def create_variant_b():
    """Stylized 'HC' letters with pulse/radar effect - brand focused"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2
    
    # Colors - modern gradient
    cyan = (0, 212, 255, 255)
    blue = (65, 105, 225, 255)
    purple = (138, 43, 226, 200)
    dark = (20, 25, 40, 255)
    white = (255, 255, 255, 255)
    
    # Background circle with gradient effect
    for r in range(320, 180, -3):
        ratio = (320 - r) / 140
        red = int(20 + 30 * ratio)
        green = int(25 + 35 * ratio)
        blue_val = int(40 + 50 * ratio)
        alpha = int(200 + 55 * ratio)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(red, green, blue_val, alpha))
    
    # Pulse rings around the center
    for i, r in enumerate([260, 230, 200]):
        alpha = 120 - i * 30
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=(0, 212, 255, alpha), width=2)
    
    # Main "HC" text - large and bold
    font_hc = get_font(220, bold=True)
    hc_text = "HC"
    bbox = draw.textbbox((0, 0), hc_text, font=font_hc)
    hw = bbox[2] - bbox[0]
    hh = bbox[3] - bbox[1]
    hx = cx - hw // 2
    hy = cy - hh // 2 - 20
    
    # HC text with subtle shadow
    draw.text((hx + 4, hy + 4), hc_text, font=font_hc, fill=(0, 0, 0, 80))
    draw.text((hx, hy), hc_text, font=font_hc, fill=white)
    
    # Accent line through HC (like a news ticker / data stream)
    line_y = cy + 80
    # Animated-looking dashes
    dash_positions = [-100, -60, -20, 20, 60, 100]
    for i, pos in enumerate(dash_positions):
        x = cx + pos
        alpha = 255 - abs(i - 3) * 50
        length = 30 if i % 2 == 0 else 15
        draw.line([(x, line_y), (x + length, line_y)], fill=(0, 212, 255, alpha), width=4)
    
    # Small label below
    font_label = get_font(36)
    label = "hot content bridge"
    bbox2 = draw.textbbox((0, 0), label, font=font_label)
    lw = bbox2[2] - bbox2[0]
    lx = cx - lw // 2
    ly = line_y + 40
    draw.text((lx, ly), label, font=font_label, fill=(150, 180, 210, 255))
    
    # Corner accents (subtle tech details)
    corner_len = 40
    corner_color = (0, 212, 255, 100)
    # Top-left
    draw.line([(170, 170), (170 + corner_len, 170)], fill=corner_color, width=2)
    draw.line([(170, 170), (170, 170 + corner_len)], fill=corner_color, width=2)
    # Top-right
    draw.line([(630, 170), (630 - corner_len, 170)], fill=corner_color, width=2)
    draw.line([(630, 170), (630, 170 + corner_len)], fill=corner_color, width=2)
    # Bottom-left
    draw.line([(170, 630), (170 + corner_len, 630)], fill=corner_color, width=2)
    draw.line([(170, 630), (170, 630 - corner_len)], fill=corner_color, width=2)
    # Bottom-right
    draw.line([(630, 630), (630 - corner_len, 630)], fill=corner_color, width=2)
    draw.line([(630, 630), (630, 630 - corner_len)], fill=corner_color, width=2)
    
    return img


# =============================================================================
# VARIANT C: NEWS + Heat Bar (新闻热度风)
# =============================================================================
def create_variant_c():
    """'NEWS' with heat/temperature indicator - conceptual"""
    img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    cx, cy = SIZE // 2, SIZE // 2
    
    # Colors
    cool = (52, 152, 219, 255)      # Blue - cool
    warm = (241, 196, 15, 255)      # Yellow - warm  
    hot = (231, 76, 60, 255)        # Red - hot
    dark = (25, 28, 38, 255)
    white = (255, 255, 255, 255)
    gray = (150, 155, 170, 255)
    
    # Dark background card
    draw.rounded_rectangle([120, 180, 680, 620], radius=25, fill=dark)
    
    # "NEWS" text at top
    font_news = get_font(100, bold=True)
    news_text = "NEWS"
    bbox = draw.textbbox((0, 0), news_text, font=font_news)
    nw = bbox[2] - bbox[0]
    nx = cx - nw // 2
    ny = 230
    draw.text((nx, ny), news_text, font=font_news, fill=white)
    
    # Heat bar / temperature indicator below text
    bar_x = 180
    bar_y = 380
    bar_width = 440
    bar_height = 24
    
    # Bar background
    draw.rounded_rectangle([bar_x, bar_y, bar_x + bar_width, bar_y + bar_height], 
                          radius=12, fill=(40, 45, 60, 255))
    
    # Gradient fill (cool -> warm -> hot)
    segment_width = bar_width // 3
    # Cool segment (blue)
    draw.rounded_rectangle([bar_x, bar_y, bar_x + segment_width, bar_y + bar_height],
                          radius=12, fill=cool)
    # Warm segment (yellow)
    draw.rectangle([bar_x + segment_width, bar_y, bar_x + segment_width * 2, bar_y + bar_height],
                   fill=warm)
    # Hot segment (red)
    draw.rounded_rectangle([bar_x + segment_width * 2, bar_y, bar_x + bar_width, bar_y + bar_height],
                          radius=12, fill=hot)
    
    # Heat indicator pointer (showing "HOT" position)
    indicator_x = bar_x + int(bar_width * 0.82)  # Position at hot end
    # Triangle pointer
    pointer_points = [
        (indicator_x, bar_y - 15),
        (indicator_x - 12, bar_y - 35),
        (indicator_x + 12, bar_y - 35),
    ]
    draw.polygon(pointer_points, fill=hot)
    
    # "HOT" label above pointer
    font_hot = get_font(28, bold=True)
    hot_label = "HOT"
    bbox2 = draw.textbbox((0, 0), hot_label, font=font_hot)
    hlw = bbox2[2] - bbox2[0]
    draw.text((indicator_x - hlw // 2, bar_y - 75), hot_label, font=font_hot, fill=hot)
    
    # Temperature labels under bar
    font_small = get_font(22)
    draw.text((bar_x, bar_y + 35), "NORMAL", font=font_small, fill=gray)
    draw.text((bar_x + bar_width // 2 - 30, bar_y + 35), "TRENDING", font=font_small, fill=warm)
    draw.text((bar_x + bar_width - 50, bar_y + 35), "🔥 HOT", font=font_small, fill=hot)
    
    # Subtitle
    font_sub = get_font(32)
    sub_text = "Content Bridge"
    bbox3 = draw.textbbox((0, 0), sub_text, font=font_sub)
    sw = bbox3[2] - bbox3[0]
    sx = cx - sw // 2
    sy = 520
    draw.text((sx, sy), sub_text, font=font_sub, fill=gray)
    
    # Small decorative dots (representing data sources)
    dot_colors = [cool, (46, 204, 113, 255), warm, hot, purple := (155, 89, 182, 255)]
    for i, color in enumerate(dot_colors):
        dx = 220 + i * 80
        dy = 570
        draw.ellipse([dx - 8, dy - 8, dx + 8, dy + 8], fill=color)
    
    return img


# =============================================================================
# MAIN EXECUTION
# =============================================================================
if __name__ == "__main__":
    print("Creating Simplified Hot Content Logos...")
    print("=" * 50)
    
    # Create Variant A: HOT + Flame
    print("\n[1/3] Creating Variant A: HOT + Flame...")
    logo_a = create_variant_a()
    path_a = os.path.join(OUTPUT_DIR, "hot_content_v2_a_hot_flame.png")
    logo_a.save(path_a, 'PNG')
    print(f"    Saved: {path_a}")
    
    # Create Variant B: HC Monogram
    print("\n[2/3] Creating Variant B: HC Monogram...")
    logo_b = create_variant_b()
    path_b = os.path.join(OUTPUT_DIR, "hot_content_v2_bc_monogram.png")
    logo_b.save(path_b, 'PNG')
    print(f"    Saved: {path_b}")
    
    # Create Variant C: NEWS + Heat Bar
    print("\n[3/3] Creating Variant C: NEWS + Heat Bar...")
    logo_c = create_variant_c()
    path_c = os.path.join(OUTPUT_DIR, "hot_content_v2_c_news_heat.png")
    logo_c.save(path_c, 'PNG')
    print(f"    Saved: {path_c}")
    
    print("\n" + "=" * 50)
    print("All simplified logos created successfully!")
    print(f"\nOutput directory: {OUTPUT_DIR}")
    print("Files:")
    print(f"  - {os.path.basename(path_a)} (HOT + Flame - Direct)")
    print(f"  - {os.path.basename(path_b)} (HC Monogram - Brand)")
    print(f"  - {os.path.basename(path_c)} (NEWS + Heat Bar - Conceptual)")
