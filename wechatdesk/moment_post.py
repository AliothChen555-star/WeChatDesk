"""The Moments composer. Every path to the final click requires an explicit audience."""

import hashlib
import time

import win32gui as gui
from PIL import Image, ImageChops, ImageOps, ImageStat

from . import moment_view as mv
from .capture import nearby_windows, owned_by
from .controls import Clipboard, activate, click
from .errors import DeskError, require
from .files import file_path, fingerprint
from .ocr import lines
from .vision import compact


def media_files(paths, opts):
    require(
        isinstance(paths, list) and len(paths) <= 9, "invalid_media", "请使用 1–9 张图片或一个视频。"
    )
    files = [file_path(p, opts.get("send_roots", [])) for p in paths]
    require(len(set(files)) == len(files), "invalid_media", "附件不能重复。")
    for f in files:
        require('"' not in str(f) and str(f).isprintable(), "invalid_media", "媒体文件路径无效。")
        ext = f.suffix.lower()
        if ext in {".mp4", ".mov"}:
            require(len(files) == 1, "invalid_media", "视频只能单独发表。")
            with f.open("rb") as stream:
                require(
                    stream.read(12)[4:8] in (b"ftyp", b"moov", b"wide"),
                    "invalid_media",
                    "视频格式无法核对。",
                )
        else:
            require(
                ext in {".png", ".jpg", ".jpeg", ".bmp"},
                "invalid_media",
                "请用 PNG、JPEG、BMP 图片或 MP4、MOV 视频。",
            )
            with Image.open(f) as img:
                require(
                    img.format in {"JPEG", "PNG", "BMP"} and not getattr(img, "is_animated", False),
                    "invalid_media",
                    "只支持普通静态图片。",
                )
                img.verify()
    return files


def popup(main, test, timeout=2.4):
    until = time.monotonic() + timeout
    while True:
        found = [u for u in nearby_windows(main) if owned_by(u, main) and test(u)]
        if len(found) == 1:
            return found[0]
        require(not found, "ambiguous_popup", "微信出现了多个相同的操作窗口。")
        if time.monotonic() >= until:
            raise DeskError("missing_popup", "未识别到唯一的微信操作窗口。")
        time.sleep(0.12)


def composer(main, timeout=2.4):
    return popup(
        main,
        lambda u: (
            u.label == "朋友圈"
            and abs(u.rect[2] - u.rect[0] - round(410 * u.scale)) <= round(6 * u.scale)
        ),
        timeout,
    )


def picker_controls(win):
    win.ensure(True)
    controls = {}

    def collect(h, _):
        if gui.IsWindowVisible(h) and gui.IsWindowEnabled(h):
            controls[(gui.GetClassName(h), gui.GetDlgCtrlID(h))] = h

    gui.EnumChildWindows(win.hwnd, collect, None)
    field, button = controls.get(("Edit", 1148)), controls.get(("Button", 1))
    require(
        field and button and "打开" in gui.GetWindowText(button) and ("ComboBox", 1136) in controls,
        "wrong_dialog",
        "无法确认微信图片选择框。",
    )

    def center(h):
        x, y, r, b = gui.GetWindowRect(h)
        return gui.ScreenToClient(win.hwnd, ((x + r) // 2, (y + b) // 2))

    return center(field), center(button)


def choose_files(main, files):
    win = popup(
        main, lambda u: u.label in {"选择文件", "打开"} and gui.GetClassName(u.hwnd) == "#32770", 5
    )
    time.sleep(0.26)
    field, button = picker_controls(win)
    box = win.rect
    value = str(files[0]) if len(files) == 1 else " ".join('"' + str(p) + '"' for p in files)
    with Clipboard() as clip:
        click(win, box, field)
        time.sleep(0.14)
        clip.write(value)
        clip.paste(win)
        time.sleep(0.2)
        require(clip.compare_editor(win, value), "path_mismatch", "文件选择框的路径与所选素材不符。")
        require(picker_controls(win) == (field, button), "wrong_dialog", "文件选择框变化。")
        click(win, box, button)
        time.sleep(0.42)


def open_editor(main, files):
    from .moment_album import album_left

    activate(main)
    require(
        not any(owned_by(u, main) and u.label == "朋友圈" for u in nearby_windows(main)),
        "draft_present",
        "已有朋友圈编辑窗口，请先处理已有草稿。",
    )
    box = main.rect
    im = main.capture()
    require(album_left(im, main.scale) is None, "album_open", "请先返回朋友圈时间线。")
    d = mv.detect(im, main.scale)
    require(mv.camera(im, main.scale), "no_camera", "未能核实朋友圈相机图标，请回到页面顶部。")
    click(main, box, d.camera, right=not files)
    if files:
        choose_files(main, files)
    else:
        menu = popup(main, lambda u: "ToolSaveBits" in gui.GetClassName(u.hwnd))
        time.sleep(0.2)
        snap = menu.capture(auxiliary=True)
        require(
            abs(snap.width - d.p(210)) <= d.p(6)
            and abs(snap.height - d.p(124)) <= d.p(6)
            and mv.label(snap, mv.rect(menu.scale, 27, 61, 183, 98), {"发表文字"}, threshold=True),
            "wrong_menu",
            "未识别到发表文字菜单。",
        )
        click(menu, menu.rect, mv.rect(menu.scale, 70, 78), owner=main)
    editor = composer(main, 6)
    time.sleep(0.36)
    editor.ensure(True)
    return editor


def check_composer(im, s):
    """Locate the audience row by both its text and its position, not the media count."""
    p = lambda x: round(x * s)
    require(
        abs(im.width - p(410)) <= p(6) and p(425) <= im.height <= p(950),
        "wrong_editor",
        "朋友圈编辑器尺寸异常。",
    )
    start = im.height - p(242)
    controls = lines(im, (p(48), start, p(370), im.height - p(34)), zoom=3)
    found = [line for line in controls if "谁可以看" in compact(line.text) and line.x < p(114)]
    if len(found) != 1:
        found = [
            line
            for line in lines(im, zoom=3)
            if "谁可以看" in compact(line.text) and line.x < p(114) and line.y > start
        ]
    require(
        len(found) == 1 and abs(found[0].center[1] - (im.height - p(156))) <= p(9),
        "wrong_editor",
        "没有可靠定位到谁可以看。",
    )
    y = found[0].center[1]
    require(
        any(
            "提醒谁看" in compact(line.text) and abs(line.center[1] - (y - p(53))) <= p(9)
            for line in controls
        )
        or mv.label(im, (p(86), y - p(76), p(172), y - p(30)), {"提醒谁看"}),
        "wrong_editor",
        "提醒区域不可识别。",
    )
    extra = ImageStat.Stat(im.crop((p(170), y - p(69), p(322), y - p(36)))).stddev
    require(max(extra) < 4, "unexpected_mention", "检测到额外的提醒对象或遮挡，停止操作。")
    return y


def scope_label(im, s, y):
    # Windows OCR sometimes drops two-character labels. Repeat only this same small region.
    p = lambda x: round(x * s)
    crop = im.crop((p(286), y - p(15), p(332), y + p(15)))
    strip = Image.new("RGB", (crop.width * 3, crop.height))
    for i in range(3):
        strip.paste(crop, (crop.width * i, 0))
    for z in (3, 2, 4):
        text = compact("".join(l.text for l in lines(strip, zoom=z)))
        if text in {"私密私密私密", "公开公开公开"}:
            return "private" if text.startswith("私密") else "public"
    value = mv.label(im, (p(268), y - p(23), p(332), y + p(21)), {"私密", "公开"})
    require(value, "unknown_audience", "无法准确识别动态范围，禁止发表。")
    return "private" if value == "私密" else "public"


def audience_state(im, s):
    """Validate both descriptions and unique selection of one per-post audience."""
    p = lambda x: round(x * s)
    require(
        abs(im.width - p(410)) <= p(5) and abs(im.height - p(485)) <= p(6),
        "unknown_audience",
        "范围选择窗口尺寸异常。",
    )
    ocr = lines(im, zoom=3)

    def word_at(y, words):
        return any(
            l.x < p(106) and abs(l.center[1] - p(y)) < p(8) and compact(l.text) in words for l in ocr
        )

    require(
        word_at(68, {"谁可以看"})
        and word_at(140, {"所有朋友可见"})
        and word_at(182, {"私密"})
        and word_at(200, {"仅自己可见", "仅目己可见"}),
        "unknown_audience",
        "没有同时识别到私密及仅自己可见选项。",
    )
    marks = []
    for y in [129, 189, 249, 309]:
        marks.append(
            sum(
                mv.green(im.getpixel(mv.rect(s, x, y + dy)))
                for x, dy in [(60, 0), (69, 0), (65, -5), (65, 5), (61, 3), (69, 3)]
            )
            >= 4
        )
    require(
        sum(marks) == 1 and any(marks[:2]), "unknown_audience", "当前为自定义范围或未能核实唯一选中项。"
    )
    return "private" if marks[1] else "public"


def verify_scope(editor, expected, *, allow_private=False):
    require(expected in {"private", "public"}, "invalid_audience", "请明确指定 private 或 public。")
    editor.ensure(True)
    box = editor.rect
    im = editor.capture(auxiliary=True)
    s = editor.scale
    y = check_composer(im, s)
    actual = scope_label(im, s, y)
    require(
        actual == expected or allow_private and expected == "private" and actual == "public",
        "audience_mismatch",
        "当前范围与指定范围不符，不会自动扩大可见范围。",
    )
    click(editor, box, (round(338 * s), y))
    time.sleep(0.32)
    picker = popup(editor, lambda u: gui.GetForegroundWindow() == u.hwnd)
    picker.ensure(True)
    targetbox = picker.rect
    first = audience_state(picker.capture(auxiliary=True), picker.scale)
    require(first == actual, "audience_mismatch", "范围标记与编辑器不一致。")
    if first != expected:
        require(expected == "private" and allow_private, "audience_mismatch", "禁止扩大可见范围。")
        click(picker, targetbox, mv.rect(picker.scale, 65, 189))
        time.sleep(0.3)
    snap = picker.capture(auxiliary=True)
    require(audience_state(snap, picker.scale) == expected, "audience_mismatch", "未能确认所选范围。")
    require(
        mv.solid_green(snap, mv.rect(picker.scale, 94, 405, 118, 422)),
        "wrong_dialog",
        "未识别到范围确认按钮。",
    )
    click(picker, targetbox, mv.rect(picker.scale, 142, 413))
    time.sleep(0.38)
    editor.ensure(True)
    require(editor.rect == box, "window_changed", "切换范围时编辑器发生变化。")
    im = editor.capture(auxiliary=True)
    require(
        scope_label(im, s, check_composer(im, s)) == expected,
        "audience_mismatch",
        "当前动态的范围标记未通过二次检查。",
    )
    return im


def empty_body(im, s):
    area = mv.rect(s, 51, 50, 354, 117)
    for z in (2, 3, 4):
        text = compact("".join(line.text for line in lines(im, area, z)))
        if "一刻的想法" in text:
            # A placeholder has no other high contrast foreground pixels besides a blinking caret.
            gray = im.crop(area).convert("L")
            bg = ImageStat.Stat(gray).median[0]
            return sum(
                gray.point(lambda a, b=bg: 255 if abs(a - b) > 115 else 0).getprojection()[0]
            ) <= round(3 * s)
    return False


def check_text(editor, text, *, write=False):
    editor.ensure(True)
    box = editor.rect
    im = editor.capture(auxiliary=True)
    check_composer(im, editor.scale)
    if write or not text:
        require(empty_body(im, editor.scale), "draft_present", "编辑区并非空白，未覆盖草稿。")
    if not text:
        return im
    place = mv.rect(editor.scale, 86, 70)
    with Clipboard() as clip:
        click(editor, box, place)
        time.sleep(0.12)
        if write:
            require(
                empty_body(editor.capture(auxiliary=True), editor.scale),
                "draft_present",
                "编辑区内容已变。",
            )
            clip.write(text)
            clip.paste(editor)
            time.sleep(0.25)
        require(clip.compare_editor(editor, text), "draft_mismatch", "实际朋友圈文案与请求不一致。")
        click(editor, box, place)
        time.sleep(0.16)
    return im


def similar_photo(area, path):
    with Image.open(path) as raw:
        ref = ImageOps.exif_transpose(raw).convert("RGBA")
        bg = Image.new("RGBA", ref.size, "white")
        bg.alpha_composite(ref)
        fitted = ImageOps.fit(bg.convert("RGB"), area.size, method=Image.Resampling.LANCZOS)
    a, b = [x.resize((24, 24), Image.Resampling.BOX) for x in (area, fitted)]
    return max(ImageStat.Stat(ImageChops.difference(a, b)).mean) < 16


def media_seal(im, s, files):
    if not files:
        require(
            abs(im.height - round(450 * s)) <= round(10 * s),
            "unexpected_media",
            "文字动态的编辑器尺寸已变化。",
        )
        return "text"
    # Bind all material between the entry field and mentions. The cursor is outside this region.
    end = im.height - round(240 * s)
    area = im.crop((round(48 * s), round(160 * s), round(360 * s), end))
    require(area.height >= round(70 * s), "missing_media", "没有检测到图片或视频预览。")
    if files[0].suffix.lower() not in {".mp4", ".mov"}:

        def tile(i):
            x, y = 57 + 100 * (i % 3), 169 + 100 * (i // 3)
            return im.crop(mv.rect(s, x, y, x + 96, y + 96))

        for i, path in enumerate(files):
            require(
                similar_photo(tile(i), path), "thumbnail_mismatch", "缩略图内容或顺序和指定图片不一致。"
            )
        if len(files) < 9:
            plus = tile(len(files)).convert("L")
            a, b = plus.size
            corners = [
                plus.getpixel((round(a * x), round(b * y)))
                for x, y in ((0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8))
            ]
            require(
                max(corners) - min(corners) < 8
                and abs(plus.getpixel((a // 2, b // 2)) - corners[0]) > 24,
                "unexpected_media",
                "无法确认最后一张图片后是空的添加位。",
            )
    else:
        require(max(ImageStat.Stat(area).stddev) > 12, "missing_media", "无法核实视频预览。")
    return hashlib.sha256(area.tobytes()).hexdigest()


def seal(editor, files, audience, *, foreground=True):
    editor.ensure(foreground)
    im = editor.capture(auxiliary=True)
    s = editor.scale
    y = check_composer(im, s)
    require(scope_label(im, s, y) == audience, "audience_mismatch", "动态的可见范围已变，已停止。")
    button = (round(145 * s), im.height - round(72 * s))
    require(
        mv.solid_green(
            im, (round(94 * s), button[1] - round(7 * s), round(118 * s), button[1] + round(7 * s))
        ),
        "not_ready",
        "发表按钮尚不可用。",
    )
    return [editor.identity, im.size, media_seal(im, s, files)], button


def complete_draft(editor, text, files, audience):
    verify_scope(editor, audience, allow_private=True)
    check_text(editor, text, write=True)
    return seal(editor, files, audience)[0]


def prepare(main, text, files, audience):
    return complete_draft(open_editor(main, files), text, files, audience)


def read_back(main, text, files, previous):
    """Conservative local evidence. Never retry a click or assume server delivery."""
    until = time.monotonic() + 12
    good = 0
    while time.monotonic() < until:
        time.sleep(0.6)
        if not gui.IsWindowEnabled(main.hwnd):
            continue
        im = main.capture()
        d = mv.detect(im, main.scale)
        posts = mv.cards(im, d)
        if not posts or posts[0].id in previous:
            good = 0
            continue
        first = posts[0]
        own = im.crop(mv.rect(main.scale, 12, 42, 48, 78)).resize((16, 16))
        observed = im.crop(first.avatar).resize((16, 16))
        if max(ImageStat.Stat(ImageChops.difference(own, observed)).mean) > 25:
            good = 0
            continue
        info = first.describe(im, d)
        body = compact("".join(info["content_ocr"]))
        caption = compact(text)
        just_now = any("刚刚" in item or "1分钟前" in item for item in info["time_ocr"])
        photo = len(files) == 1 and files[0].suffix.lower() not in {".mp4", ".mov"}
        if not just_now or (not caption and not photo) or caption and not body.startswith(caption):
            good = 0
            continue
        if photo:
            # A square preview needs matching image evidence too when the picture is square.
            with Image.open(files[0]) as img:
                square = img.width == img.height
            if square:
                x = first.body[0] + d.p(2)
                y = first.button[1] - d.p(22)
                if not any(
                    similar_photo(im.crop((x, y - d.p(n), x + d.p(n), y)), files[0])
                    for n in (244, 183, 180)
                ):
                    good = 0
                    continue
            elif not caption:
                return False
        good += 1
        if good >= 2:
            return True
    return False


def publish(main, editor, text, files, audience, expected, original_files, mark):
    # Never select a new audience on commit. Verify the picker and the resulting label again.
    activate(editor)
    previous = set()
    if audience == "public":
        before = main.capture()
        d = mv.detect(before, main.scale)
        previous = {card.id for card in mv.cards(before, d)}
    verify_scope(editor, audience)
    require(
        [fingerprint(path) for path in files] == original_files,
        "file_changed",
        "选中的媒体文件发生变化。",
    )
    observed = check_text(editor, text)
    box = editor.rect
    signature, button = seal(editor, files, audience)
    require(signature == expected, "draft_mismatch", "预演后编辑窗口或素材发生了变化。")
    final = editor.capture(auxiliary=True)
    require(observed.size == final.size, "draft_mismatch", "编辑器尺寸已变化。")
    region = mv.rect(editor.scale, 52, 48, 358, 120)
    diff = ImageChops.difference(observed.crop(region), final.crop(region)).convert("L")
    require(
        sum(diff.point(lambda a: 255 if a > 36 else 0).getprojection()[0]) <= round(3 * editor.scale),
        "draft_mismatch",
        "核对后正文发生改变，已停止发表。",
    )
    require(
        scope_label(final, editor.scale, check_composer(final, editor.scale)) == audience
        and media_seal(final, editor.scale, files) == expected[-1],
        "draft_mismatch",
        "临提交时范围或素材已变化。",
    )
    mark()
    click(editor, box, button)
    if audience == "private":
        from .moment_album import verify_private

        deadline = time.monotonic() + 7
        while not gui.IsWindowEnabled(main.hwnd) and time.monotonic() < deadline:
            time.sleep(0.28)
        time.sleep(0.75)
        return verify_private(main, text, files, open_album=True)
    return read_back(main, text, files, previous)
