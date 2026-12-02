# -*- coding: utf-8 -*-
"""纯 PIL 表格渲染：不依赖 wkhtmltoimage / 浏览器 / HTML 引擎。

两种用法：
    from img_table import render_table, render_html_table
    render_table('out.png', title='进度表', header=[...], rows=[[...], ...])
    render_html_table(html_string, 'out.png')     # 直接吃 HTMLTable 生成的 HTML

单元格写成 (文本, colspan) 或直接写字符串（colspan=1）。
"""
import os
import re
from html.parser import HTMLParser
from PIL import Image, ImageDraw, ImageFont

# 优先用项目里已有的字体，找不到再退回系统字体
_FONT_CANDIDATES = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), 'simhei.ttf'),
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\simhei.ttf',
    r'C:\Windows\Fonts\simsun.ttc',
]


def _font(size):
    for p in _FONT_CANDIDATES:
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _cell(row, i):
    """取第 i 格，统一成 (文本, colspan, 填充色)。"""
    if i >= len(row):
        return None
    c = row[i]
    if isinstance(c, tuple):
        fill = c[2] if len(c) > 2 else None
        return (str(c[0]), int(c[1]) if len(c) > 1 else 1, fill)
    return (str(c), 1, None)


def _expand(row):
    """把带 colspan 的行展开成 [(文本, 起始列, 跨列数, 填充色), ...]。"""
    out, col = [], 0
    i = 0
    while True:
        c = _cell(row, i)
        if c is None:
            break
        text, span, fill = c
        out.append((text, col, span, fill))
        col += span
        i += 1
    return out


def _measure(rows, pad_x, font):
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    n_cols = max([max([c + sp for _, c, sp, _ in _expand(r)] or [1])
                  for r in rows]) if rows else 1
    widths = [60] * n_cols
    for row in rows:
        for text, col, span, _ in _expand(row):
            if span != 1:
                continue
            w = probe.textlength(text, font=font) + pad_x * 2
            if col < n_cols:
                widths[col] = max(widths[col], int(w))
    for row in rows:
        for text, col, span, _ in _expand(row):
            if span == 1:
                continue
            need = int(probe.textlength(text, font=font)) + pad_x * 2
            have = sum(widths[col:col + span])
            if need > have and span:
                add = (need - have) // span + 1
                for k in range(col, min(col + span, n_cols)):
                    widths[k] += add
    return widths


def render_table(path, title, header, rows, col_widths=None,
                 font_size=22, title_size=30,
                 bg='#ffffff', title_bg='#2b4490', title_fg='#ffffff',
                 head_bg='#48a6fb', head_fg='#ffffff',
                 row_a='#ffffff', row_b='#f2f7fd',
                 border='#c9d6e8', fg='#222222',
                 pad_x=18, pad_y=12, margin=24, radius=10):
    """把二维表格画成 PNG。col_widths 给定时按它排版，否则按内容自适应。"""
    f_body, f_head, f_title = _font(font_size), _font(font_size), _font(title_size)
    d_probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    all_rows = ([header] if header else []) + list(rows)

    if col_widths is None:
        col_widths = _measure(all_rows, pad_x, f_body)

    total_w = sum(col_widths)
    row_h = font_size + pad_y * 2

    # 标题折行：caption 可能很长（进度表那条带指令提示），超出表格宽度要换行
    title_lines = []
    if title:
        # 先用 \n 硬换行（插件可以在 caption 里指定断点），再按宽度软换行
        for _seg in str(title).split('\n'):
            line = ''
            for ch in _seg:
                if d_probe.textlength(line + ch, font=f_title) > total_w - pad_x * 2:
                    title_lines.append(line)
                    line = ch
                else:
                    line += ch
            title_lines.append(line)
    title_line_h = title_size + 8
    title_h = (title_line_h * len(title_lines) + pad_y * 2) if title_lines else 0
    height = margin * 2 + title_h + row_h * len(all_rows)

    img = Image.new('RGB', (total_w + margin * 2, height), bg)
    d = ImageDraw.Draw(img)
    x0, y0 = margin, margin

    if title:
        d.rounded_rectangle([x0, y0, x0 + total_w, y0 + title_h],
                            radius=radius, fill=title_bg)
        for _li, _ln in enumerate(title_lines):
            tw = d.textlength(_ln, font=f_title)
            d.text((x0 + (total_w - tw) / 2,
                    y0 + pad_y - 2 + _li * title_line_h), _ln, font=f_title, fill=title_fg)

    def draw_row(row, top, fill, fg_color, font):
        d.rectangle([x0, top, x0 + total_w, top + row_h], fill=fill)
        for text, col, span, cell_fill in _expand(row):
            cx = x0 + sum(col_widths[:col])
            cw = sum(col_widths[col:col + span]) or (total_w - sum(col_widths[:col]))
            if cell_fill:
                d.rectangle([cx, top, cx + cw, top + row_h], fill=cell_fill)
            tw_ = d.textlength(text, font=font)
            d.text((cx + (cw - tw_) / 2, top + pad_y - 2), text, font=font, fill=fg_color)
        merged = set()
        for _, col, span, _f in _expand(row):
            for k in range(col + 1, col + span):
                merged.add(k)
        acc = x0
        for idx, w in enumerate(col_widths[:-1]):
            acc += w
            if idx + 1 in merged:
                continue
            d.line([acc, top, acc, top + row_h], fill=border, width=1)
        d.line([x0, top, x0 + total_w, top], fill=border, width=1)

    y = y0 + title_h
    for i, row in enumerate(all_rows):
        if header and i == 0:
            draw_row(row, y, head_bg, head_fg, f_head)
        else:
            k = i - (1 if header else 0)
            draw_row(row, y, row_a if k % 2 == 0 else row_b, fg, f_body)
        y += row_h
    d.rectangle([x0, y0 + title_h, x0 + total_w, y], outline=border, width=1)

    img.save(path)
    return path


# --------------------------------------------------------------------------
# 直接吃 HTML 表格（HTMLTable.to_html() 的输出）
# --------------------------------------------------------------------------

_COLOR_RE = re.compile(r'background-color\s*:\s*(#[0-9a-fA-F]{3,6})')
_FONTSIZE_RE = re.compile(r'font-size\s*:\s*(\d+)\s*px')


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []          # [{'cells': [(text, span, fill)], 'is_head': bool}]
        self._row = None
        self._cell = None
        self._buf = []
        self._cell_style = ''
        self._row_style = ''
        self.font_size = None
        self.caption = ''
        self._in_caption = False
        self._cap_buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        style = a.get('style') or ''
        if tag == 'table' and self.font_size is None:
            m = _FONTSIZE_RE.search(style)
            if m:
                self.font_size = int(m.group(1))
        elif tag == 'tr':
            self._row = {'cells': [], 'is_head': False}
            self._row_style = style
        elif tag in ('td', 'th'):
            if self._row is None:
                self._row = {'cells': [], 'is_head': False}
            self._cell = tag
            self._buf = []
            self._cell_style = style
            self._span = int(a.get('colspan') or 1)
        elif tag == 'caption':
            self._in_caption = True
            self._cap_buf = []
        elif tag == 'br':
            if self._in_caption:
                self._cap_buf.append(' ')
            else:
                self._buf.append(' ')

    def handle_endtag(self, tag):
        if tag == 'caption':
            self._in_caption = False
            # 只压缩空格/制表符，保留 \n —— 插件用它在 caption 里指定换行点
            _cap = ''.join(self._cap_buf)
            self.caption = '\n'.join(
                re.sub(r'[ \t\r\f\v]+', ' ', ln).strip()
                for ln in _cap.split('\n')).strip()
        if tag in ('td', 'th') and self._cell:
            text = ''.join(self._buf).strip()
            text = re.sub(r'\s+', ' ', text)
            m = _COLOR_RE.search(self._cell_style)
            fill = m.group(1) if m else None
            self._row['cells'].append((text, self._span, fill))
            if self._cell == 'th':
                self._row['is_head'] = True
            self._cell = None
        elif tag == 'tr' and self._row is not None:
            if self._row['cells']:
                m = _COLOR_RE.search(self._row_style)
                if m:
                    # 整行底色：只给没单独设色的格子补
                    self._row['cells'] = [
                        (t, s, f or m.group(1)) for (t, s, f) in self._row['cells']
                    ]
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._in_caption:
            self._cap_buf.append(data)
        elif self._cell:
            self._buf.append(data)


def parse_html_table(html):
    p = _TableParser()
    p.feed(html)
    p.close()
    return p.rows, p.font_size, p.caption


def render_html_table(html, path, title=None, font_size=None, **kw):
    """把 HTMLTable 生成的 HTML 用 PIL 画成图，参数同 render_table。"""
    rows, fs, caption = parse_html_table(html)
    if not rows:
        raise ValueError('HTML 里没有表格')
    fs = font_size or fs or 20
    if title is None:
        title = caption
    matrix = [r['cells'] for r in rows]
    # 插件把数据行也当表头行 append 了，这里只认第一行是表头，其余按数据行斑马纹画
    if rows[0]['is_head']:
        return render_table(path, title or '', matrix[0], matrix[1:],
                            font_size=fs, title_size=fs + 8, **kw)
    return render_table(path, title or '', None, matrix,
                        font_size=fs, title_size=fs + 8, **kw)


if __name__ == '__main__':
    header = ['昵称', '第1刀', '第2刀', '第3刀', 'SL']
    rows = [
        ['小鲸鱼', '1,250,000', '尾刀 860,000', '—', '√'],
        ['吹雪', '1,180,000', '1,180,000', '补偿 620,000', ''],
        ['白饭团', '尾刀 340,000', '—', '—', '√'],
        ['摸鱼中', '980,000', '1,020,000', '—', ''],
    ]
    render_table('demo_table.png', '进度表 · 34周目 2号BOSS', header, rows)
    print('ok -> demo_table.png')





def render_boss_strip(rows, width, row_h=68, bg='#e9f2fd',
                      title_fg='#2b4490', sub='#5a7091', fg='#222222',
                      track='#c9dbf1', track_line='#8fb2d8',
                      divider='#c9dcf3', border='#b9cde8',
                      font_size=17, sub_size=14, hp_size=17, pct_size=14):
    """五只 BOSS 的紧凑状态带：一列一只，1~5 横排。

    两行：上行「1号 39周目 ▬▬▬ 45%」（长椭圆就是血量条），下行「6.95亿 / 15.40亿」。
    已击杀的 pct 传 None，条子留空写「—」，下行只写「已击杀」。
    """
    def _sq(v):
        return str(v).replace(' ', '').replace('\u3000', '')

    n = max(len(rows), 1)
    col_w = width / float(n)
    img = Image.new('RGB', (width, row_h), bg)
    d = ImageDraw.Draw(img)
    f_no, f_sub, f_pct = _font(font_size), _font(sub_size), _font(pct_size)
    f_hp = _font(hp_size)

    d.line([0, 0, width, 0], fill=border)
    d.line([0, row_h - 1, width, row_h - 1], fill=border)
    for i in range(1, n):
        x = int(col_w * i)
        d.line([x, 10, x, row_h - 10], fill=divider)

    bar_w, bar_h = 74, 10
    for i, (cyc, boss, hp_text, full_text, pct) in enumerate(rows):
        if pct is not None:
            pct = int(pct)
        cx = col_w * i + col_w / 2.0

        seg_no, seg_cy = _sq(boss), _sq(cyc)
        lab = '—' if pct is None else ('%d%%' % pct)
        # 五列的条子用固定偏移，跨列对齐才不歪
        x0 = col_w * i
        lx = x0 + (col_w - 214) / 2.0
        d.text((lx, 11), seg_no, font=f_no, fill=title_fg)
        _w = d.textlength(seg_no, font=f_no)
        d.text((lx + _w + 7, 13), seg_cy, font=f_sub, fill=sub)
        x = lx + 106

        by = 17
        # 空槽也给描边，不然和底色糊在一起看不出条子有多长
        d.rounded_rectangle([x, by, x + bar_w, by + bar_h],
                            radius=bar_h / 2.0, fill=track,
                            outline=track_line, width=1)
        if pct is not None and pct > 0:
            frac = max(min(pct, 100), 0) / 100.0
            color = '#3fa45b' if pct >= 50 else ('#f0a020' if pct >= 20 else '#e05252')
            d.rounded_rectangle([x, by, x + max(bar_w * frac, bar_h), by + bar_h],
                                radius=bar_h / 2.0, fill=color,
                                outline=track_line, width=1)
        x += bar_w + 8
        d.text((x, 13), lab, font=f_pct, fill=title_fg)

        t2 = _sq(hp_text) if pct is None else '%s / %s' % (_sq(hp_text), _sq(full_text))
        w4 = d.textlength(t2, font=f_hp)
        d.text((cx - w4 / 2.0, 36), t2, font=f_hp, fill=sub)
    return img

def render_html_stack(htmls, path, title=None, gap=16, gaps=None,
                      title_gap=None, bg='#ffffff',
                      title_bg='#2b4490', title_fg='#ffffff',
                      title_size=26, pad_x=18, pad_y=12,
                      margin=24, radius=10, stretch=True, **kw):
    """把多段内容竖向拼成一张图，title 横跨顶部。

    htmls 的每一项可以是：HTML 字符串 / PIL Image / 可调用对象 f(width)->Image。
    可调用对象用来画需要先知道总宽度的东西（比如五只 BOSS 的状态条）。
    """
    import os as _os
    import tempfile as _tf
    kw.pop('margin', None)

    def _one(h, col_widths=None):
        rows, fs, _cap = parse_html_table(h)
        if not rows:
            return None, 0
        fs = fs or 20
        matrix = [r['cells'] for r in rows]
        ncols = max(sum(c[1] for c in r['cells']) for r in rows)
        fd, tmp = _tf.mkstemp(suffix='.jpg')
        _os.close(fd)
        try:
            if rows[0]['is_head']:
                render_table(tmp, '', matrix[0], matrix[1:], font_size=fs,
                             title_size=fs + 8, margin=0,
                             col_widths=col_widths, **kw)
            else:
                render_table(tmp, '', None, matrix, font_size=fs,
                             title_size=fs + 8, margin=0,
                             col_widths=col_widths, **kw)
            im = Image.open(tmp)
            im.load()
            return im.convert('RGB'), ncols
        finally:
            try:
                _os.remove(tmp)
            except OSError:
                pass

    # 第一轮：先量出 HTML 表的宽度，才能给可调用对象定宽
    items = []
    for h in htmls:
        if isinstance(h, Image.Image):
            items.append([h, h.convert('RGB'), 0, 'img'])
        elif callable(h):
            items.append([h, None, 0, 'fn'])
        else:
            im, nc = _one(h)
            items.append([h, im, nc, 'html'])

    W = max((it[1].width for it in items if it[1] is not None), default=0)
    if W == 0:
        raise ValueError('没有可用的表格或图片')

    for it in items:
        if it[3] == 'fn':
            it[1] = it[0](W).convert('RGB')

    if stretch:
        for it in items:
            if it[3] == 'html' and it[1].width < W and it[2] > 0:
                cw = [W // it[2]] * it[2]
                cw[-1] += W - sum(cw)
                im2, _nc = _one(it[0], col_widths=cw)
                if im2 is not None:
                    it[1] = im2

    ims = [it[1] for it in items]
    f_title = _font(title_size)
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    title_lines = []
    if title:
        for seg in str(title).split('\n'):
            line = ''
            for ch in seg:
                if probe.textlength(line + ch, font=f_title) > W - pad_x * 2:
                    title_lines.append(line)
                    line = ch
                else:
                    line += ch
            title_lines.append(line)
    title_line_h = title_size + 8
    title_h = (title_line_h * len(title_lines) + pad_y * 2) if title_lines else 0

    # 各段之间的间距可单独给（比如标题条和状态带要贴死，中间不留白）
    if gaps is None:
        gaps = [gap] * max(len(ims) - 1, 0)
    tg = gap if title_gap is None else title_gap

    H = (margin * 2 + title_h + sum(im.height for im in ims)
         + sum(gaps[:len(ims) - 1]))
    canvas = Image.new('RGB', (W + margin * 2, H), bg)
    d = ImageDraw.Draw(canvas)

    if title_lines:
        d.rounded_rectangle([margin, margin, margin + W, margin + title_h],
                            radius=(0 if tg == 0 else radius), fill=title_bg)
        for i, ln in enumerate(title_lines):
            tw = d.textlength(ln, font=f_title)
            d.text((margin + (W - tw) / 2, margin + pad_y - 2 + i * title_line_h),
                   ln, font=f_title, fill=title_fg)

    y = margin + title_h + tg
    for i, im in enumerate(ims):
        canvas.paste(im, (margin + (W - im.width) // 2, y))
        y += im.height + (gaps[i] if i < len(gaps) else gap)

    canvas.save(path)
    return path
