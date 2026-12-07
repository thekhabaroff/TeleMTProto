# shellcheck shell=bash

mtproto_env_quote() {
    python3 - "$1" <<'PYEOF'
import shlex
import sys
print(shlex.quote(sys.argv[1] if len(sys.argv) > 1 else ""))
PYEOF
}

mtproto_html_escape() {
    python3 - "$1" <<'PYEOF'
import html
import sys
print(html.escape(sys.argv[1] if len(sys.argv) > 1 else "", quote=True), end="")
PYEOF
}

mtproto_rich_html_sanitize() {
    python3 - "$1" <<'PYEOF'
import html
import re
import sys
import urllib.parse
text = (sys.argv[1] if len(sys.argv) > 1 else "").strip().replace("\r\n", "\n").replace("\r", "\n")
if re.search(r"&lt;\s*/?\s*(font|span|b|strong|i|em|u|div|p|br|a|img)\b", text, re.I):
    text = html.unescape(text)
if not text:
    print("", end="")
    raise SystemExit
text = re.sub(r"<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>", "", text, flags=re.I | re.S)
text = re.sub(r"\s+on[a-z0-9_-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", text, flags=re.I | re.S)
text = re.sub(r"javascript\s*:", "", text, flags=re.I)
url_re = re.compile(r"(https?://[^\s<]+)", re.I)

def safe_url(raw, image=False):
    raw = html.unescape(str(raw or "").strip())
    if image:
        compact = re.sub(r"\s+", "", raw)
        if len(compact) <= 260000 and re.fullmatch(r"data:image/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=]+", compact, re.I):
            return html.escape(compact, quote=True)
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return html.escape(raw, quote=True)

def escape_text(raw):
    raw = str(raw or "").replace("&amp;nbsp;", "&nbsp;").replace("\xa0", "&nbsp;")
    return html.escape(raw, quote=False).replace("&amp;nbsp;", "&nbsp;")

def link_plain(raw):
    result = []
    pos = 0
    for match in url_re.finditer(raw):
        result.append(escape_text(raw[pos:match.start()]))
        url = match.group(1).rstrip(".,);]")
        tail = match.group(1)[len(url):]
        safe = safe_url(url)
        if safe:
            label = html.escape(url, quote=False)
            result.append(f'<a href="{safe}" target="_blank" rel="noopener noreferrer">{label}</a>')
        else:
            result.append(escape_text(match.group(1)))
        result.append(escape_text(tail))
        pos = match.end()
    result.append(escape_text(raw[pos:]))
    return "".join(result)

def autolink_html(markup):
    parts = re.split(r"(<[^>]+>)", markup)
    return "".join(part if part.startswith("<") and part.endswith(">") else link_plain(part) for part in parts)

if "<" not in text and ">" not in text:
    print(link_plain(text).replace("\n", "<br>")[:260000], end="")
    raise SystemExit
allowed = {"b", "strong", "i", "em", "u", "span", "div", "p", "br", "font", "a", "img"}
color_re = re.compile(r"(?:^|;)\s*color\s*:\s*(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)", re.I)
stroke_color_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke-color\s*:\s*(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)", re.I)
stroke_width_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke-width\s*:\s*((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px)", re.I)
stroke_shorthand_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke\s*:\s*(?:((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px)\s+(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)|(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)\s+((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px))", re.I)
align_re = re.compile(r"text-align\s*:\s*(left|center|right|justify)", re.I)
weight_re = re.compile(r"font-weight\s*:\s*(bold|[6-9]00)", re.I)
italic_re = re.compile(r"font-style\s*:\s*italic", re.I)
underline_re = re.compile(r"text-decoration(?:-line)?\s*:\s*[^;]*underline", re.I)
size_re = re.compile(r"font-size\s*:\s*((?:100|[1-9][0-9]|[1-9])px)", re.I)
family_re = re.compile(r"font-family\s*:\s*([A-Za-zА-Яа-яЁё0-9 _,'\"-]{1,80})", re.I)
font_color_re = re.compile(r"\scolor\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I | re.S)

def attr_value(attrs, name):
    found = re.search(r"\s{}\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))".format(re.escape(name)), attrs or "", re.I | re.S)
    if not found:
        return ""
    return next((g for g in found.groups()[1:] if g is not None), "")

def clean_tag(match):
    raw = match.group(0)
    found = re.match(r"<\s*(/?)\s*([a-z0-9]+)([^>]*)>", raw, re.I | re.S)
    if not found:
        return html.escape(raw, quote=False)
    closing, name, attrs = found.groups()
    name = name.lower()
    if name not in allowed:
        return html.escape(raw, quote=False)
    if closing:
        if name in ("br", "img"):
            return ""
        return "</span>" if name == "font" else f"</{name}>"
    if name == "br":
        return "<br>"
    if name == "a":
        href = safe_url(attr_value(attrs, "href"))
        return f'<a href="{href}" target="_blank" rel="noopener noreferrer">' if href else "<a>"
    if name == "img":
        src = safe_url(attr_value(attrs, "src"), image=True)
        if not src:
            return ""
        alt = html.escape(attr_value(attrs, "alt")[:120], quote=True)
        img_styles = []
        raw_style = attr_value(attrs, "style")
        width_px = 0
        width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{1,4})px", raw_style or "", re.I)
        raw_width = attr_value(attrs, "width").strip()
        if width_match:
            width_px = int(width_match.group(1) or 0)
        elif re.fullmatch(r"[0-9]{1,4}", raw_width or ""):
            width_px = int(raw_width)
        if 16 <= width_px <= 1200:
            img_styles.append(f"width:{width_px}px")
            img_styles.append("height:auto")
        style_attr = f' style="{";".join(img_styles)}"' if img_styles else ""
        return f'<img src="{src}" alt="{alt}" loading="lazy"{style_attr}>'
    class_name = attr_value(attrs, "class").strip()
    raw_style = attr_value(attrs, "style")
    if name == "div" and class_name == "telemtproto-message-canvas":
        width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{2,4})px", raw_style, re.I)
        height_match = re.search(r"(?:^|;)\s*min-height\s*:\s*([0-9]{1,4})px", raw_style, re.I)
        width_px = max(320, min(5000, int(width_match.group(1)))) if width_match else 0
        height_px = max(180, min(5000, int(height_match.group(1)))) if height_match else 180
        width_style = f"width:{width_px}px;" if width_px else ""
        return f'<div class="telemtproto-message-canvas" style="position:relative;{width_style}min-height:{height_px}px">'
    if name == "span" and class_name == "telemtproto-image-box":
        left_match = re.search(r"(?:^|;)\s*left\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
        top_match = re.search(r"(?:^|;)\s*top\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)px", raw_style, re.I)
        transform_match = re.search(r"(?:^|;)\s*transform\s*:\s*(translateX\(-(?:50|100)%\))", raw_style, re.I)
        if left_match and left_match.group(2) == "%":
            left_value = f"{max(-100.0, min(200.0, float(left_match.group(1)))):.4f}%"
        elif left_match:
            left_value = f"{max(-5000.0, min(5000.0, float(left_match.group(1)))):.3f}".rstrip("0").rstrip(".") + "px"
        else:
            left_value = "0px"
        top_px = max(-5000.0, min(5000.0, float(top_match.group(1)))) if top_match else 0.0
        top_value = f"{top_px:.3f}".rstrip("0").rstrip(".")
        transform = f";transform:{transform_match.group(1)}" if transform_match else ""
        object_id = attr_value(attrs, "data-object-id").strip()
        object_attr = f' data-object-id="{object_id}"' if re.fullmatch(r"[A-Za-z0-9_-]{6,80}", object_id) else ""
        return f'<span class="telemtproto-image-box"{object_attr} style="position:absolute;left:{left_value};top:{top_value}px{transform}">'
    if name == "span" and class_name == "telemtproto-text-box":
        left_match = re.search(r"(?:^|;)\s*left\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
        top_match = re.search(r"(?:^|;)\s*top\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)px", raw_style, re.I)
        width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
        align_match = align_re.search(raw_style)
        if left_match and left_match.group(2) == "%":
            left_value = f"{max(-100.0, min(200.0, float(left_match.group(1)))):.4f}%"
        elif left_match:
            left_value = f"{max(-5000.0, min(5000.0, float(left_match.group(1)))):.3f}".rstrip("0").rstrip(".") + "px"
        else:
            left_value = "0px"
        top_px = max(-5000.0, min(5000.0, float(top_match.group(1)))) if top_match else 0.0
        top_value = f"{top_px:.3f}".rstrip("0").rstrip(".")
        if width_match and width_match.group(2) == "%":
            width = f"{max(8.0, min(100.0, float(width_match.group(1)))):.3f}%"
        elif width_match:
            width = f"{max(24, min(4800, int(float(width_match.group(1)))))}px"
        else:
            width = "44px"
        align = f";text-align:{align_match.group(1).lower()}" if align_match else ""
        object_id = attr_value(attrs, "data-object-id").strip()
        object_attr = f' data-object-id="{object_id}"' if re.fullmatch(r"[A-Za-z0-9_-]{6,80}", object_id) else ""
        return f'<span class="telemtproto-text-box"{object_attr} style="position:absolute;left:{left_value};top:{top_value}px;width:{width}{align}">'
    styles = []
    sm = re.search(r"style\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", attrs or "", re.I | re.S)
    style = ""
    if sm:
        style = next((g for g in sm.groups()[1:] if g is not None), "")
    color = color_re.search(style)
    if not color and name == "font":
        fm = font_color_re.search(attrs or "")
        if fm:
            raw_color = next((g for g in fm.groups()[1:] if g is not None), "").strip()
            if re.fullmatch(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]+", raw_color):
                styles.append(f"color:{raw_color}")
        font_face = attr_value(attrs, "face").strip()
        if re.fullmatch(r"[A-Za-zА-Яа-яЁё0-9 _,'-]{1,80}", font_face):
            styles.append(f"font-family:{font_face}")
    if color:
        styles.append(f"color:{color.group(1)}")
    stroke_color = stroke_color_re.search(style)
    stroke_width = stroke_width_re.search(style)
    stroke_shorthand = stroke_shorthand_re.search(style)
    stroke_color_value = stroke_color.group(1) if stroke_color else ""
    stroke_width_value = stroke_width.group(1) if stroke_width else ""
    if stroke_shorthand and not (stroke_color_value and stroke_width_value):
        stroke_width_value = stroke_shorthand.group(1) or stroke_shorthand.group(4) or ""
        stroke_color_value = stroke_shorthand.group(2) or stroke_shorthand.group(3) or ""
    if stroke_color_value and stroke_width_value and stroke_color_value.lower() != "transparent":
        styles.append(f"-webkit-text-stroke-color:{stroke_color_value}")
        styles.append(f"-webkit-text-stroke-width:{stroke_width_value}")
        styles.append("paint-order:stroke fill")
    align = align_re.search(style)
    if align:
        styles.append(f"text-align:{align.group(1).lower()}")
    weight = weight_re.search(style)
    if weight:
        weight_value = weight.group(1).lower()
        styles.append(f"font-weight:{'700' if weight_value == 'bold' else weight_value}")
    if italic_re.search(style):
        styles.append("font-style:italic")
    if underline_re.search(style):
        styles.append("text-decoration:underline")
    size = size_re.search(style)
    if size:
        styles.append(f"font-size:{size.group(1)}")
    family = family_re.search(style)
    if family:
        styles.append(f"font-family:{family.group(1).strip()}")
    tag = "span" if name == "font" else name
    class_attr = ' class="telemtproto-text-content"' if name == "span" and class_name == "telemtproto-text-content" else ""
    attr = f' style="{";".join(styles)}"' if styles else ""
    return f"<{tag}{class_attr}{attr}>"
cleaned = autolink_html(re.sub(r"</?[^>]+>", clean_tag, text))
print(cleaned.replace("\n", "<br>")[:260000], end="")
PYEOF
}

mtproto_json_string() {
    python3 - "$1" <<'PYEOF'
import json
import sys
print(json.dumps(sys.argv[1] if len(sys.argv) > 1 else ""))
PYEOF
}

mtproto_comment_logo_extract() {
    python3 - "$1" <<'PYEOF'
import re
import sys

html = sys.argv[1] if len(sys.argv) > 1 else ""
img_re = r'<img\b[^>]*\bsrc="([^"]+)"[^>]*>'
a_re = re.compile(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\s*(' + img_re + r')\s*</a>', re.I | re.S)
img_only_re = re.compile(img_re, re.I | re.S)
match = a_re.search(html)
if match:
    href = match.group(1)
    src = match.group(3)
    print(f'<a class="logo-link" href="{href}" target="_blank" rel="noopener noreferrer"><img class="logo custom-logo" src="{src}" alt=""></a>', end="")
    raise SystemExit
match = img_only_re.search(html)
if match:
    src = match.group(1)
    print(f'<img class="logo custom-logo" src="{src}" alt="">', end="")
PYEOF
}

mtproto_comment_logo_remove_first() {
    python3 - "$1" <<'PYEOF'
import re
import sys

html = sys.argv[1] if len(sys.argv) > 1 else ""
img_re = r'<img\b[^>]*\bsrc="[^"]+"[^>]*>'
a_re = re.compile(r'<a\b[^>]*\bhref="[^"]+"[^>]*>\s*' + img_re + r'\s*</a>', re.I | re.S)
img_only_re = re.compile(img_re, re.I | re.S)
next_html, n = a_re.subn("", html, count=1)
if not n:
    next_html, _ = img_only_re.subn("", html, count=1)
next_html = re.sub(r'(?:<br>\s*){2,}', '<br>', next_html).strip()
next_html = re.sub(r'^(?:<br>\s*)+|(?:<br>\s*)+$', '', next_html).strip()
print(next_html, end="")
PYEOF
}

mtproto_page_layout_values() {
    python3 - "${PROXY_PAGE_LAYOUT:-}" <<'PYEOF'
import json
import sys

try:
    value = json.loads(sys.argv[1] or "{}")
except (TypeError, ValueError, json.JSONDecodeError):
    value = {}
if not isinstance(value, dict):
    value = {}

def number(raw, default, low, high):
    try:
        return max(low, min(high, float(raw)))
    except (TypeError, ValueError):
        return default

original = False
width = number(value.get("width"), 1600, 320, 5000)
height_default = 900
height = number(value.get("height"), height_default, 180, 5000)
objects = value.get("objects") if isinstance(value.get("objects"), dict) else {}
print("1" if original else "0")
print(round(width, 2))
print(round(height, 2))
for key in ("ad", "telegramLogo", "serviceLogo", "title", "animation", "connectLabel", "button", "discord", "telegramLink"):
    point = objects.get(key) if isinstance(objects.get(key), dict) else {}
    print(round(number(point.get("x"), -1, -5000, 5000), 2))
    print(round(number(point.get("y"), -1, -5000, 5000), 2))
    print(round(number(point.get("scale"), 1, 0.25, 4), 3))
PYEOF
}

mtproto_page_object_style() {
    local _x="${1:--1}" _y="${2:--1}" _scale="${3:-1}" _default_y="${4:-50}"
    [[ "$_scale" =~ ^[0-9]+([.][0-9]+)?$ ]] || _scale="1"
    if [[ "$_x" =~ ^-?[0-9]+([.][0-9]+)?$ ]] && [[ "$_y" =~ ^-?[0-9]+([.][0-9]+)?$ ]] \
        && [[ ! "$_x" =~ ^-1([.]0+)?$ ]] && [[ ! "$_y" =~ ^-1([.]0+)?$ ]]; then
        printf 'left:%spx;top:%spx;transform:scale(%s);transform-origin:top left' "$_x" "$_y" "$_scale"
    else
        printf 'left:50%%;top:%s%%;transform:translate(-50%%,-50%%) scale(%s);transform-origin:center center' "$_default_y" "$_scale"
    fi
}

# Генерирует HTML connect-страницу для редиректа в Telegram
mtproto_write_proxy_page() {
    local _domain="${1:-${SERVER_IP:-}}"
    local _secret="${2:-${PROXY_SECRET:-}}"
    local _port="${3:-${PROXY_PORT:-}}"
    local _name="${4:-${PROXY_NAME:-}}"
    [ -z "$_secret" ] || [ -z "$_port" ] || [ -z "$_domain" ] && return 0
    local _display_name="${_name:-MTProto Proxy}"
    local _description="${PROXY_DESCRIPTION:-}"
    local _display_name_html="" _description_html="" _telegram_logo_html="" _service_logo_html=""
    local _progress_html="" _progress_style="" _title_html="" _ad_label_html="" _connect_label_html="" _button_html=""
    local _discord_html="" _telegram_link_html="" _background_html="" _background_mode="width" _show_telegram_logo="" _show_service_logo=""
    local _page_original="0" _page_width="1600" _page_height="900" _page_canvas_html="" _page_system_html="" _page_layout_json=""
    local _theme_accent="#2AABEE" _theme_hover="#3a6d9e" _theme_button="#2b5278" _theme_bg="#17212b" _theme_second="#30e7c2"
    if [ "${PROXY_APPLY_THEME:-0}" = "1" ]; then
        case "${PROXY_THEME:-standard}" in
            lagoon)   _theme_accent="#00e0c7"; _theme_hover="#00ffd1"; _theme_button="#12645d"; _theme_bg="#10201f"; _theme_second="#66f4df" ;;
            deepblue) _theme_accent="#3b82f6"; _theme_hover="#60a5fa"; _theme_button="#2459a8"; _theme_bg="#111a2a"; _theme_second="#7dd3fc" ;;
            violet)   _theme_accent="#8b5cf6"; _theme_hover="#a78bfa"; _theme_button="#5939a0"; _theme_bg="#191528"; _theme_second="#c4b5fd" ;;
            emerald)  _theme_accent="#10b981"; _theme_hover="#34d399"; _theme_button="#167257"; _theme_bg="#10231d"; _theme_second="#6ee7b7" ;;
            amber)    _theme_accent="#f59e0b"; _theme_hover="#fbbf24"; _theme_button="#81560c"; _theme_bg="#261d10"; _theme_second="#fde68a" ;;
            rose)     _theme_accent="#ec4899"; _theme_hover="#f472b6"; _theme_button="#8c2d61"; _theme_bg="#27131f"; _theme_second="#f9a8d4" ;;
            red)      _theme_accent="#ff3038"; _theme_hover="#ff5960"; _theme_button="#7d242a"; _theme_bg="#241517"; _theme_second="#ff5960" ;;
            purple)   _theme_accent="#a855f7"; _theme_hover="#c084fc"; _theme_button="#6c2b99"; _theme_bg="#21142a"; _theme_second="#d8b4fe" ;;
        esac
    fi
    _display_name_html="$(mtproto_html_escape "$_display_name")"
    _description_html="$(mtproto_rich_html_sanitize "$_description")"
    _logo_html='<svg class="logo telegram-mark" viewBox="0 0 240 240" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="tg" x1="120" y1="240" x2="120" y2="0" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#1d93d2"/><stop offset="1" stop-color="#38b0e3"/></linearGradient></defs><circle cx="120" cy="120" r="120" fill="url(#tg)"/><path d="M81.229 128.772l14.237 39.406s1.78 3.687 3.686 3.687 30.255-29.492 30.255-29.492l31.525-60.89L81.737 118.6Z" fill="#c8daea"/><path d="m100.106 138.878-2.733 29.046s-1.144 8.9 7.754 0 17.415-15.763 17.415-15.763" fill="#a9c6d8"/><path d="m81.486 130.178-29.286-9.542s-3.5-1.42-2.373-4.64c.232-.664.7-1.229 2.1-2.2 6.489-4.523 120.106-45.36 120.106-45.36s3.208-1.081 5.1-.362a2.766 2.766 0 0 1 1.885 2.055 9.357 9.357 0 0 1 .254 2.585c-.009.752-.1 1.449-.169 2.542-.692 11.165-21.4 94.493-21.4 94.493s-1.239 4.876-5.678 5.043a8.13 8.13 0 0 1-5.925-2.292c-8.711-7.493-38.819-27.727-45.472-32.177a1.27 1.27 0 0 1-.546-.9c-.093-.469.417-1.05.417-1.05s52.426-46.6 53.821-51.492c.108-.379-.3-.566-.848-.4-3.482 1.281-63.844 39.4-70.506 43.607a3.21 3.21 0 0 1-1.48.09Z" fill="#fff"/></svg>'
    _telegram_logo_html="$_logo_html"
    _service_logo_html='<span class="mt-logo"><b>MT</b><i>PROTO</i></span>'
    if [ -n "${PROXY_LOGO_URL:-}" ]; then
        local _logo_url_html
        _logo_url_html="$(mtproto_html_escape "${PROXY_LOGO_URL:-}")"
        _service_logo_html="<img class=\"custom-logo\" src=\"${_logo_url_html}\" alt=\"\" loading=\"lazy\">"
    fi
    _show_telegram_logo="${PROXY_SHOW_TELEGRAM_LOGO:-}"
    _show_service_logo="${PROXY_SHOW_SERVICE_LOGO:-}"
    if [ -z "$_show_telegram_logo" ]; then
        [ "${PROXY_HIDE_LOGO:-0}" != "1" ] && [ -z "${PROXY_LOGO_URL:-}" ] && _show_telegram_logo="1" || _show_telegram_logo="0"
    fi
    if [ -z "$_show_service_logo" ]; then
        [ "${PROXY_HIDE_LOGO:-0}" != "1" ] && [ -n "${PROXY_LOGO_URL:-}" ] && _show_service_logo="1" || _show_service_logo="0"
    fi
    if [ "${PROXY_HIDE_TITLE:-0}" = "1" ]; then
        _title_html=""
    else
        _title_html="<h1>${_display_name_html}</h1>"
    fi
    if [ "${PROXY_SHOW_AD_LABEL:-0}" = "1" ]; then
        _ad_label_html='Реклама'
    fi
    _progress_style="${PROXY_CONNECT_ANIMATION_STYLE:-line}"
    case "$_progress_style" in
        line|pulse|dots|wave|scan) ;;
        *) _progress_style="line" ;;
    esac
    if [ "${PROXY_CONNECT_ANIMATION:-0}" = "1" ]; then
        if [ "$_progress_style" = "dots" ]; then
            _progress_html="<div class=\"connect-progress connect-style-dots\" aria-hidden=\"true\"><i></i><i></i><i></i></div>"
        else
            _progress_html="<div class=\"connect-progress connect-style-${_progress_style}\" aria-hidden=\"true\"><span></span></div>"
        fi
    fi
    if [ "${PROXY_CONNECT_LABEL:-0}" = "1" ]; then
        _connect_label_html='Подключение ...'
    fi
    # Используем домен как указан (SERVER_IP может быть доменом или IP).
    # Всегда используем порт, выбранный при установке (PROXY_PORT).
    local _tg_url="tg://proxy?server=${_domain}&port=${_port}&secret=${_secret}"
    local _tg_url_html _tg_url_js
    _tg_url_html="$(mtproto_html_escape "$_tg_url")"
    _tg_url_js="$(mtproto_json_string "$_tg_url")"
    if [ "${PROXY_HIDE_CONNECT_BUTTON:-0}" != "1" ]; then
        _button_html="<a class=\"btn\" id=\"btn\" href=\"${_tg_url_html}\">
    <svg viewBox=\"0 0 24 24\"><path d=\"M22 2L11 13\"/><path d=\"M22 2L15 22 11 13 2 9l20-7z\"/></svg>
    Подключиться
  </a>"
    fi
    local _discord_icon='<img class="social-logo" src="data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iNjUiIGhlaWdodD0iNDgiIHZpZXdCb3g9IjAgMCA2NSA0OCIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPHBhdGggZD0iTTQxLjIzNTEgMEM0MC42MTY0IDEuMDk4NjYgNDAuMDYwNyAyLjIzNTIgMzkuNTU1NiAzLjM5N0MzNC43NTY5IDIuNjc3MTkgMjkuODY5NyAyLjY3NzE5IDI1LjA1ODQgMy4zOTdDMjQuNTY1OCAyLjIzNTIgMjMuOTk3NiAxLjA5ODY2IDIzLjM3ODggMEMxOC44NzA1IDAuNzcwMzI0IDE0LjQ3NTkgMi4xMjE1NSAxMC4zMDg1IDQuMDI4NDFDMi4wNDk2NyAxNi4yNjUyIC0wLjE4NTUzMSAyOC4xODYzIDAuOTI1NzU1IDM5Ljk0MzJDNS43NjIzOCA0My41MTcgMTEuMTc5OSA0Ni4yNDQ3IDE2Ljk1MSA0Ny45ODc0QzE4LjI1MTcgNDYuMjQ0NyAxOS40MDA5IDQ0LjM4ODMgMjAuMzg1OSA0Mi40NTYyQzE4LjUxNjkgNDEuNzYxNiAxNi43MTExIDQwLjg5MDMgMTQuOTgxIDM5Ljg4QzE1LjQzNTYgMzkuNTUxNyAxNS44Nzc2IDM5LjIxMDcgMTYuMzA3IDM4Ljg4MjRDMjYuNDQ3NSA0My42NTU5IDM4LjE5MTcgNDMuNjU1OSA0OC4zNDQ5IDM4Ljg4MjRDNDguNzc0MiAzOS4yMzYgNDkuMjE2MiAzOS41NzcgNDkuNjcwOCAzOS44OEM0Ny45NDA4IDQwLjkwMjkgNDYuMTM0OSA0MS43NjE2IDQ0LjI1MzMgNDIuNDY4OEM0NS4yMzgzIDQ0LjQwMDkgNDYuMzg3NSA0Ni4yNTczIDQ3LjY4ODIgNDhDNTMuNDU5MyA0Ni4yNTczIDU4Ljg3NjggNDMuNTQyMiA2My43MTM0IDM5Ljk2ODRDNjUuMDI2OCAyNi4zMjk5IDYxLjQ2NTYgMTQuNTA5OSA1NC4zMDU0IDQuMDQxMDRDNTAuMTUwNyAyLjEzNDE4IDQ1Ljc1NjEgMC43ODI5NTIgNDEuMjQ3OCAwLjAyNTI1NjVMNDEuMjM1MSAwWk0yMS44MDAzIDMyLjcwNzJDMTguNjgxMSAzMi43MDcyIDE2LjA5MjMgMjkuODc4NSAxNi4wOTIzIDI2LjM4MDRDMTYuMDkyMyAyMi44ODI0IDE4LjU4MDEgMjAuMDQxIDIxLjc4NzYgMjAuMDQxQzI0Ljk5NTIgMjAuMDQxIDI3LjU0NjEgMjIuODk1IDI3LjQ5NTYgMjYuMzgwNEMyNy40NDUxIDI5Ljg2NTggMjQuOTgyNiAzMi43MDcyIDIxLjgwMDMgMzIuNzA3MlpNNDIuODM4OSAzMi43MDcyQzM5LjcwNzEgMzIuNzA3MiAzNy4xNDM2IDI5Ljg3ODUgMzcuMTQzNiAyNi4zODA0QzM3LjE0MzYgMjIuODgyNCAzOS42MzE0IDIwLjA0MSA0Mi44Mzg5IDIwLjA0MUM0Ni4wNDY1IDIwLjA0MSA0OC41ODQ4IDIyLjg5NSA0OC41MzQzIDI2LjM4MDRDNDguNDgzOCAyOS44NjU4IDQ2LjAyMTMgMzIuNzA3MiA0Mi44Mzg5IDMyLjcwNzJaIiBmaWxsPSIjNTg2NUYyIi8+Cjwvc3ZnPgo=" alt="Discord">'
    if [ "${PROXY_SHOW_DISCORD_LINK:-0}" = "1" ]; then
        local _discord_url_html=""
        case "${PROXY_DISCORD_URL:-}" in http://*|https://*) _discord_url_html="$(mtproto_html_escape "${PROXY_DISCORD_URL:-}")" ;; esac
        [ -n "$_discord_url_html" ] && _discord_html="<a href=\"${_discord_url_html}\" target=\"_blank\" rel=\"noopener noreferrer\">${_discord_icon}</a>" || _discord_html="$_discord_icon"
    fi
    if [ "${PROXY_SHOW_TELEGRAM_LINK:-0}" = "1" ]; then
        local _telegram_url_html=""
        case "${PROXY_TELEGRAM_URL:-}" in http://*|https://*) _telegram_url_html="$(mtproto_html_escape "${PROXY_TELEGRAM_URL:-}")" ;; esac
        [ -n "$_telegram_url_html" ] && _telegram_link_html="<a href=\"${_telegram_url_html}\" target=\"_blank\" rel=\"noopener noreferrer\">${_telegram_logo_html}</a>" || _telegram_link_html="$_telegram_logo_html"
    fi
    if [ "${PROXY_BACKGROUND_ENABLED:-0}" = "1" ] && [ -n "${PROXY_BACKGROUND_URL:-}" ]; then
        local _background_url_html=""
        case "${PROXY_BACKGROUND_URL:-}" in http://*|https://*|data:image/png\;base64,*|data:image/jpeg\;base64,*|data:image/jpg\;base64,*|data:image/gif\;base64,*|data:image/webp\;base64,*) _background_url_html="$(mtproto_html_escape "${PROXY_BACKGROUND_URL:-}")" ;; esac
        _background_mode="${PROXY_BACKGROUND_MODE:-width}"
        case "$_background_mode" in original|height|width|tile) ;; *) _background_mode="width" ;; esac
        [ -n "$_background_url_html" ] && _background_html="<div class=\"telemtproto-page-background mode-${_background_mode}\" style=\"background-image:url('${_background_url_html}')\"></div>"
    fi
    local _page_values=() _ad_style="" _telegram_logo_style="" _service_logo_style="" _title_style="" _animation_style="" _connect_label_style="" _button_style="" _discord_style="" _telegram_link_style=""
    mapfile -t _page_values < <(mtproto_page_layout_values)
    _page_original="${_page_values[0]:-0}"
    _page_width="${_page_values[1]:-1600}"
    _page_height="${_page_values[2]:-900}"
    _ad_style="$(mtproto_page_object_style "${_page_values[3]:--1}" "${_page_values[4]:--1}" "${_page_values[5]:-1}" 6)"
    _telegram_logo_style="$(mtproto_page_object_style "${_page_values[6]:--1}" "${_page_values[7]:--1}" "${_page_values[8]:-1}" 50)"
    _service_logo_style="$(mtproto_page_object_style "${_page_values[9]:--1}" "${_page_values[10]:--1}" "${_page_values[11]:-1}" 36)"
    _title_style="$(mtproto_page_object_style "${_page_values[12]:--1}" "${_page_values[13]:--1}" "${_page_values[14]:-1}" 33)"
    _animation_style="$(mtproto_page_object_style "${_page_values[15]:--1}" "${_page_values[16]:--1}" "${_page_values[17]:-1}" 81)"
    _connect_label_style="$(mtproto_page_object_style "${_page_values[18]:--1}" "${_page_values[19]:--1}" "${_page_values[20]:-1}" 67)"
    _button_style="$(mtproto_page_object_style "${_page_values[21]:--1}" "${_page_values[22]:--1}" "${_page_values[23]:-1}" 89)"
    _discord_style="$(mtproto_page_object_style "${_page_values[24]:--1}" "${_page_values[25]:--1}" "${_page_values[26]:-1}" 52)"
    _telegram_link_style="$(mtproto_page_object_style "${_page_values[27]:--1}" "${_page_values[28]:--1}" "${_page_values[29]:-1}" 60)"
    _page_layout_json="$(mtproto_json_string "${PROXY_PAGE_LAYOUT:-}")"
    [ -n "$_ad_label_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-ad\" style=\"${_ad_style}\">Реклама</div>"
    [ "$_show_telegram_logo" = "1" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-logo\" style=\"${_telegram_logo_style}\"><span class=\"spinner\" aria-hidden=\"true\"></span>${_telegram_logo_html}</div>"
    [ "$_show_service_logo" = "1" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-service-logo\" style=\"${_service_logo_style}\">${_service_logo_html}</div>"
    [ -n "$_title_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-title\" style=\"${_title_style}\">${_title_html}</div>"
    [ -n "$_progress_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-animation\" style=\"${_animation_style}\">${_progress_html}</div>"
    [ -n "$_connect_label_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-connect-label\" style=\"${_connect_label_style}\">${_connect_label_html}</div>"
    [ -n "$_button_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-button\" style=\"${_button_style}\">${_button_html}</div>"
    [ -n "$_discord_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-social\" style=\"${_discord_style}\">${_discord_html}</div>"
    [ -n "$_telegram_link_html" ] && _page_system_html+="<div class=\"telemtproto-page-object telemtproto-page-social\" style=\"${_telegram_link_style}\">${_telegram_link_html}</div>"
    _page_canvas_html="<div class=\"telemtproto-page-viewport\"><div class=\"telemtproto-page-canvas\" data-original=\"${_page_original}\" data-design-width=\"${_page_width}\" data-design-height=\"${_page_height}\" style=\"width:${_page_width}px;height:${_page_height}px\">${_background_html}${_description_html}${_page_system_html}</div></div>"
    local _html_path="${_MT_CONNECT_HTML_PATH:-/var/www/html/connect.html}"
    mkdir -p "$(dirname "$_html_path")" || return 1
    chmod 0755 "$(dirname "$_html_path")" || return 1
    cat > "$_html_path" << HTMLEOF
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${_display_name_html}</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#17212b;color:#fff;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;min-height:100vh;display:flex;align-items:center;justify-content:center}
.card{text-align:center;padding:2.5rem 2rem;max-width:none;width:100%}
h1{font-size:1.4rem;font-weight:700;margin-bottom:.4rem;letter-spacing:-.01em;line-height:1.15;overflow-wrap:anywhere}
.connect-note{display:block;margin:0 auto 3.35rem;color:#9aa7b4;font-size:.82rem;font-weight:800;letter-spacing:.06em;line-height:1.2;text-transform:none}
.sub{color:#7a9db8;font-size:.95rem;line-height:1.35;margin-bottom:2rem;overflow-wrap:anywhere}.sub a{color:#8ed8ff;text-decoration:underline;text-underline-offset:2px}.sub a:has(img){display:inline-block;max-width:100%;line-height:0;text-decoration:none}.sub img{display:inline-block;max-width:100%;height:auto;margin:.75rem .35rem;vertical-align:middle;border-radius:10px;border:0;background:transparent;transition:transform .18s ease,box-shadow .18s ease}.sub a img{cursor:pointer}.sub a:has(img):hover img{box-shadow:0 0 0 2px rgba(42,171,238,.22),0 0 26px rgba(42,171,238,.32);transform:translateY(-2px) scale(1.015)}
.sub .telemtproto-message-viewport{position:relative;width:100%;margin:0 auto;overflow:visible}.sub .telemtproto-message-canvas{position:absolute!important;left:50%;top:0;max-width:none;margin:0;transform-origin:top center;color:#eef4fb;font-size:12px;line-height:1.4;text-align:left}.sub .telemtproto-image-box{position:absolute;display:block;max-width:100%;line-height:0;z-index:2}.sub .telemtproto-image-box>a{display:block;max-width:100%;line-height:0}.sub .telemtproto-image-box img{display:block;max-width:100%;margin:0}
.sub .telemtproto-text-box{position:absolute;display:block;min-width:24px;max-width:none;min-height:30px;padding:7px 8px;border:0;background:transparent;color:inherit;text-align:left;line-height:1.35;white-space:pre;overflow-wrap:normal;z-index:3}.sub .telemtproto-text-content{display:block;min-height:1.35em;white-space:pre;overflow-wrap:normal}
.btn{display:inline-flex;align-items:center;gap:.5rem;padding:.8rem 2rem;border:1px solid #2AABEE;border-radius:8px;color:#fff;text-decoration:none;font-size:1rem;font-weight:650;text-shadow:0 -1px 1px rgba(0,0,0,.72);box-shadow:inset 0 0 2px rgba(133,211,255,.42),inset 0 1px 0 rgba(255,255,255,.22),0 2px 5px rgba(0,0,0,.3);transition:filter .14s ease,border-color .14s ease,box-shadow .14s ease}
.btn:hover{filter:brightness(1.06) saturate(1.035);box-shadow:inset 0 0 3px rgba(151,220,255,.52),inset 0 1px 0 rgba(255,255,255,.27),0 2px 6px rgba(0,0,0,.32),0 0 5px rgba(42,171,238,.08)}.btn:active{filter:brightness(.965) saturate(.98);box-shadow:inset 0 0 5px 2px rgba(5,9,13,.48),inset 0 1px 0 rgba(255,255,255,.07),0 1px 0 rgba(255,255,255,.14)}
.btn svg{width:20px;height:20px;fill:none;stroke:#fff;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.logo-wrap{width:96px;height:96px;margin:0 auto 1.5rem;position:relative;display:flex;align-items:center;justify-content:center}
.logo-wrap .logo{width:72px;height:72px;margin:0;display:block}
.logo-wrap .custom-logo{width:72px;height:72px;border-radius:50%;object-fit:cover;border:1px solid rgba(142,216,255,.28);background:transparent}.logo-wrap .logo-link{display:block;width:72px;height:72px;border-radius:50%;line-height:0}
.spinner{position:absolute;inset:0;border-radius:50%;border:3px solid rgba(42,171,238,.2);border-top-color:#2AABEE;animation:spin 1s linear infinite}.connect-block{margin:3.35rem auto 1.05rem}.connect-label{margin:0 0 .45rem;color:#9bb4c8;font-size:.82rem;font-weight:700;letter-spacing:.02em}.connect-progress{width:min(285px,100%);height:8px;margin:0 auto;border-radius:999px;background:rgba(16,25,35,.95);border:1px solid rgba(142,216,255,.18);overflow:hidden;display:flex;align-items:center}.connect-progress span{display:block;height:100%;border-radius:inherit;background:linear-gradient(90deg,#2AABEE,#30e7c2);box-shadow:0 0 18px rgba(42,171,238,.32)}
.connect-progress.connect-style-line span{width:100%;transform:scaleX(0);transform-origin:left center;background:linear-gradient(90deg,#2AABEE 0%,#36d8d1 62%,#30e7c2 100%);animation:connectFill 2.1s cubic-bezier(.22,.72,.24,1) infinite}.connect-progress.connect-style-pulse{position:relative}.connect-progress.connect-style-pulse span{position:absolute;left:0;width:34%;background:linear-gradient(90deg,transparent,#8ed8ff,#30e7c2,transparent);animation:connectPulse 1.65s ease-in-out infinite alternate}.connect-progress.connect-style-dots{position:relative;display:flex;align-items:center;justify-content:center;gap:7px;width:74px!important;height:16px;margin-left:auto;margin-right:auto;background:transparent;border:0;overflow:visible}.connect-progress.connect-style-dots i{display:block;width:7px;height:7px;flex:0 0 7px;border-radius:50%;background:#2AABEE;box-shadow:0 0 10px rgba(42,171,238,.35);animation:connectDots 1.15s ease-in-out infinite;-webkit-animation:connectDots 1.15s ease-in-out infinite;will-change:transform,opacity}.connect-progress.connect-style-dots i:nth-child(2){background:#36d8d1;animation-delay:.14s;-webkit-animation-delay:.14s}.connect-progress.connect-style-dots i:nth-child(3){background:#30e7c2;animation-delay:.28s;-webkit-animation-delay:.28s}.connect-progress.connect-style-wave{height:9px;background:transparent;border:0;gap:5px;overflow:visible}.connect-progress.connect-style-wave span{width:100%;height:8px;background:repeating-linear-gradient(90deg,rgba(42,171,238,.24) 0 14%,transparent 14% 18%);background-size:122% 100%;animation:connectSegments 1.35s linear infinite}.connect-progress.connect-style-scan span{width:34%;background:linear-gradient(90deg,transparent,#8ed8ff,#30e7c2,transparent);animation:connectScan 1.25s ease-in-out infinite}
@keyframes spin{to{transform:rotate(360deg)}}@keyframes connectFill{0%{transform:scaleX(0);opacity:.55}72%{transform:scaleX(1);opacity:1}100%{transform:scaleX(1);opacity:0}}@keyframes connectPulse{0%{left:0;opacity:.68}100%{left:66%;opacity:1}}@keyframes connectDots{0%,60%,100%{transform:translate3d(0,1px,0) scale(.82);opacity:.42}30%{transform:translate3d(0,-2px,0) scale(1.12);opacity:1}}@-webkit-keyframes connectDots{0%,60%,100%{-webkit-transform:translate3d(0,1px,0) scale(.82);opacity:.42}30%{-webkit-transform:translate3d(0,-2px,0) scale(1.12);opacity:1}}@keyframes connectSegments{0%{background-position:100% 0;filter:brightness(.75)}50%{filter:brightness(1.45)}100%{background-position:-22% 0;filter:brightness(.75)}}@keyframes connectScan{0%{transform:translateX(-130%)}100%{transform:translateX(300%)}}
.card{width:100%;min-height:100vh;padding:0;display:grid;place-items:center;overflow:hidden}.telemtproto-page-viewport{position:relative;overflow:hidden;flex:none}.telemtproto-page-canvas{position:absolute;left:0;top:0;transform-origin:top left;background:#17212b;color:#eef4fb;font-size:12px;line-height:1.4;text-align:left;overflow:hidden}.telemtproto-page-canvas>.telemtproto-message-canvas{position:absolute!important;inset:0!important;width:100%!important;min-height:100%!important;margin:0!important;padding:8px 9px 14px;color:#eef4fb;font-size:12px;line-height:1.4;text-align:left}.telemtproto-page-canvas a{color:#8ed8ff;text-decoration:underline;text-underline-offset:2px}.telemtproto-page-canvas .telemtproto-image-box{position:absolute;display:block;max-width:calc(100% - 18px);line-height:0;z-index:4}.telemtproto-page-canvas .telemtproto-image-box>a{display:block;max-width:100%;line-height:0;text-decoration:none}.telemtproto-page-canvas .telemtproto-image-box img{display:block;max-width:100%;height:auto;margin:0;border:0;border-radius:7px;background:transparent;transition:transform .18s ease,box-shadow .18s ease}.telemtproto-page-canvas .telemtproto-image-box>a:hover img{box-shadow:0 0 0 2px ${_theme_accent}66,0 0 26px ${_theme_accent}80;transform:translateY(-2px) scale(1.015)}.telemtproto-page-canvas .telemtproto-text-box{position:absolute;display:block;min-width:24px;max-width:none;min-height:30px;padding:7px 8px;border:0;background:transparent;color:inherit;line-height:1.35;white-space:pre;overflow-wrap:normal;z-index:5}.telemtproto-page-canvas .telemtproto-text-content{display:block;min-height:1.35em;white-space:pre;overflow-wrap:normal}.telemtproto-page-object{position:absolute;z-index:8;display:block}.telemtproto-page-ad{padding:4px 8px;color:#9aa7b4;font-size:14px;font-weight:800;letter-spacing:.06em;line-height:1.2;white-space:nowrap}.telemtproto-page-logo{width:96px;height:96px;display:grid;place-items:center}.telemtproto-page-logo .spinner{position:absolute;inset:0}.telemtproto-page-logo .logo,.telemtproto-page-logo .custom-logo{display:block;width:72px;height:72px;margin:0;border-radius:50%;object-fit:cover;background:transparent}.telemtproto-page-title{min-width:120px;padding:4px 8px;text-align:center}.telemtproto-page-title h1{margin:0;color:#fff;font-size:22px;font-weight:700;line-height:1.15;white-space:nowrap}.telemtproto-page-animation{width:285px;padding:4px;text-align:center}.telemtproto-page-animation .connect-label{margin:0 0 7px}.telemtproto-page-animation .connect-progress{width:100%;margin:0 auto}.telemtproto-page-button .btn{height:46px;padding:0 24px;white-space:nowrap}.telemtproto-page-button .btn svg{flex:none}
.telemtproto-page-background{position:absolute;inset:0;z-index:0;width:100%;height:100%;background-position:center;background-repeat:no-repeat;background-size:100% auto}.telemtproto-page-background.mode-original{background-size:auto}.telemtproto-page-background.mode-height{background-size:auto 100%}.telemtproto-page-background.mode-width{background-size:100% auto}.telemtproto-page-background.mode-tile{background-position:left top;background-repeat:repeat;background-size:auto}.telemtproto-page-canvas>.telemtproto-message-canvas{z-index:2}.telemtproto-page-service-logo{width:82px;height:82px;display:grid;place-items:center}.telemtproto-page-service-logo .custom-logo{display:block;width:72px;height:72px;object-fit:contain;background:transparent}.mt-logo{width:66px;height:66px;display:grid;grid-template-rows:1fr auto;align-content:center;border:1px solid #2b4858;border-radius:6px;background:#101a22;color:#f1f7fb;padding:6px;text-align:center;line-height:1}.mt-logo b{font-size:31px}.mt-logo i{font-style:normal;font-size:10px;font-weight:900;letter-spacing:0}.telemtproto-page-connect-label{padding:4px 8px;color:#9bb4c8;font-size:13px;font-weight:700;white-space:nowrap}.telemtproto-page-social{width:48px;height:48px;display:grid;place-items:center;border-radius:10px;transition:background-color .18s ease,box-shadow .18s ease}.telemtproto-page-social>a{display:grid;place-items:center;width:100%;height:100%;line-height:0;text-decoration:none}.telemtproto-page-social svg,.telemtproto-page-social .social-logo{display:block;width:38px;height:38px;object-fit:contain;transition:transform .18s ease}.telemtproto-page-social .logo{margin:0}.telemtproto-page-social:hover{background:${_theme_accent}14;box-shadow:0 0 0 2px ${_theme_accent}66,0 0 24px ${_theme_accent}80}.telemtproto-page-social:hover svg,.telemtproto-page-social:hover .social-logo{transform:translateY(-2px) scale(1.05)}
.telemtproto-page-social:hover{background:transparent!important;box-shadow:none!important}.telemtproto-page-social svg,.telemtproto-page-social .social-logo{transition:transform .18s ease,filter .18s ease}.telemtproto-page-social:hover svg,.telemtproto-page-social:hover .social-logo{filter:drop-shadow(0 0 1px ${_theme_accent}) drop-shadow(0 0 7px ${_theme_accent}ad);transform:translateY(-2px) scale(1.05)}
.telemtproto-page-button .btn{color:#fff!important;text-decoration:none!important;text-underline-offset:0!important}.telegram-mark path{transform:translateX(25px)}
.card,body,.telemtproto-page-canvas{background:${_theme_bg}}.telemtproto-page-canvas a{color:${_theme_hover}}.telemtproto-page-button .btn{background-color:${_theme_button}!important;background-image:linear-gradient(180deg,color-mix(in srgb,${_theme_hover} 42%,${_theme_button}) 0%,${_theme_hover} 49%,color-mix(in srgb,${_theme_button} 74%,${_theme_accent}) 50%,color-mix(in srgb,${_theme_button} 80%,#05090d) 100%)!important;border-top-color:color-mix(in srgb,${_theme_accent} 68%,#5c7183)!important;border-right-color:color-mix(in srgb,${_theme_accent} 54%,#253b4b)!important;border-bottom-color:color-mix(in srgb,${_theme_accent} 42%,#101c25)!important;border-left-color:color-mix(in srgb,${_theme_accent} 54%,#253b4b)!important}.telemtproto-page-button .btn:hover{border-top-color:color-mix(in srgb,${_theme_hover} 78%,#7690a4)!important;border-right-color:color-mix(in srgb,${_theme_accent} 64%,#2a4355)!important;border-bottom-color:color-mix(in srgb,${_theme_accent} 50%,#101c25)!important;border-left-color:color-mix(in srgb,${_theme_accent} 64%,#2a4355)!important}.telegram-mark circle{fill:${_theme_accent}!important}.telegram-mark path{transform:none!important}.spinner{border-color:${_theme_accent}33!important;border-top-color:${_theme_accent}!important}.connect-progress{border-color:${_theme_accent}3d!important}.connect-progress.connect-style-line span,.connect-progress.connect-style-pulse span,.connect-progress.connect-style-scan span{background:linear-gradient(90deg,transparent,${_theme_accent},${_theme_second},transparent)!important}.connect-progress.connect-style-line span{background:linear-gradient(90deg,${_theme_accent},${_theme_second})!important}.connect-progress.connect-style-dots i:nth-child(1){background:${_theme_accent}!important}.connect-progress.connect-style-dots i:nth-child(2){background:${_theme_hover}!important}.connect-progress.connect-style-dots i:nth-child(3){background:${_theme_second}!important}.connect-progress.connect-style-wave span{background:repeating-linear-gradient(90deg,${_theme_accent} 0 14%,transparent 14% 18%)!important}
.telemtproto-page-canvas>.telemtproto-message-canvas{padding:0!important}
@media(max-width:420px){.card{padding:0}}
</style>
</head>
<body>
<div class="card">
  ${_page_canvas_html}
</div>
<script>
var TG=${_tg_url_js},PAGE_LAYOUT_RAW=${_page_layout_json},done=false,closeTimer=null;
function applySavedContentLayout(canvas,designWidth){var layout={};try{layout=JSON.parse(PAGE_LAYOUT_RAW||'{}')||{}}catch(e){}var content=layout&&typeof layout.content==='object'?layout.content:{};canvas.querySelectorAll('[data-object-id]').forEach(function(node){var saved=content[node.getAttribute('data-object-id')];if(!saved||typeof saved!=='object')return;var left=Number(saved.x),top=Number(saved.y),savedWidth=Number(saved.width),width=savedWidth>0?savedWidth:(Number(saved.rw)>0?Number(saved.rw)*designWidth:0),scale=Math.max(.1,Math.min(8,Number(saved.scale)||1));if(Number.isFinite(left))node.style.left=left+'px';if(Number.isFinite(top))node.style.top=top+'px';if(Number.isFinite(width)&&width>0){width=Math.max(24,width);node.style.width=width+'px';var image=node.querySelector('img');if(image){image.style.width=width+'px';image.style.height='auto'}}node.style.transformOrigin='top left';node.style.transform='scale('+scale+')'})}
function preparePageCanvas(){var viewport=document.querySelector('.telemtproto-page-viewport'),canvas=document.querySelector('.telemtproto-page-canvas');if(!viewport||!canvas)return;var designWidth=Math.max(320,Number(canvas.dataset.designWidth)||1600),designHeight=Math.max(180,Number(canvas.dataset.designHeight)||900),pageUnit=Math.max(.25,Math.min(designWidth/19,designHeight/9)),pageWidth=pageUnit*19,pageHeight=pageUnit*9,pageLeft=Math.max(0,(designWidth-pageWidth)/2),pageTop=Math.max(0,(designHeight-pageHeight)/2);applySavedContentLayout(canvas,designWidth);function fit(){var availableWidth=Math.max(1,document.documentElement.clientWidth||window.innerWidth||pageWidth),availableHeight=Math.max(1,document.documentElement.clientHeight||window.innerHeight||pageHeight),scale=Math.max(.05,Math.min(availableWidth/pageWidth,availableHeight/pageHeight));viewport.style.width=Math.ceil(pageWidth*scale)+'px';viewport.style.height=Math.ceil(pageHeight*scale)+'px';canvas.style.left=(-pageLeft*scale)+'px';canvas.style.top=(-pageTop*scale)+'px';canvas.style.transform='scale('+scale+')';canvas.dataset.telemtprotoScale=String(scale)}fit();window.addEventListener('resize',fit)}
preparePageCanvas();
function trackConnectView(){try{fetch('/api/public/connect-view',{method:'POST',credentials:'same-origin',cache:'no-store',keepalive:true,headers:{'Content-Type':'application/json'},body:'{}'}).catch(function(){})}catch(e){}}
trackConnectView();
function closePage(){try{if(window.Telegram&&window.Telegram.WebApp&&typeof window.Telegram.WebApp.close==='function')window.Telegram.WebApp.close()}catch(e){}try{window.open('','_self');window.close()}catch(e){}setTimeout(function(){if(document.visibilityState==='hidden')return;try{if(history.length>1){history.back();return}}catch(e){}try{location.replace('about:blank')}catch(e){document.documentElement.innerHTML=''}},180)}
function scheduleClose(){if(closeTimer)clearTimeout(closeTimer);closeTimer=setTimeout(closePage,15000);}
function go(){if(done)return;done=true;scheduleClose();window.location.href=TG;}
scheduleClose();
setTimeout(go,1200);
// Нажатие кнопки — пускаем вручную, не прерываем дефолтный href (tg:// открывается нативно по ссылке)
var btn=document.getElementById('btn');if(btn)btn.addEventListener('click',function(){done=true;scheduleClose();});
</script>
</body>
</html>
HTMLEOF
    # Публичная страница должна читаться Nginx и при UMask=0077 у Core.
    chmod 0644 "$_html_path"
}

# Сохраняет конфиг в .env
