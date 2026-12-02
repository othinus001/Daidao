import asyncio
import base64
import os
import aiohttp
import random
import time as _time
import sqlite3
import math
from datetime import datetime, timedelta
import pytz
from io import BytesIO
from PIL import Image
import hoshino
from hoshino import Service, priv
from hoshino.typing import CQEvent
import copy
import re
import json
import nonebot
from nonebot import on_command, on_request,MessageSegment
from hoshino import sucmd,config,get_bot
from hoshino.typing import NoticeSession
from multiprocessing import Pool
import requests
import sys
try:
    import imgkit
except Exception:            # 没装 wkhtmltoimage 时不该拖垮整个插件
    imgkit = None
from HTMLTable import  HTMLTable

# 纯 PIL 表格渲染（同目录 img_table.py）。拿不到就退回 imgkit，不影响加载。
try:
    _HERE_DIR = os.path.dirname(os.path.abspath(__file__))
    if _HERE_DIR not in sys.path:
        sys.path.insert(0, _HERE_DIR)
    from img_table import (render_html_table as _render_html_table,
                           render_html_stack as _render_html_stack,
                           render_boss_strip as _render_boss_strip)
except Exception:
    _render_html_table = None
    _render_html_stack = None
    _render_boss_strip = None


def _render_html_to(html, path, title=None, **kw):
    """把 HTMLTable 的 HTML 画成图片。优先 PIL，退回 imgkit。

    html 可以是单个字符串，也可以是列表 —— 列表时按顺序竖向拼接，
    用于「五只 BOSS 的头部表」+「出刀明细表」画进同一张图。
    """
    if _render_html_table is not None:
        if isinstance(html, (list, tuple)):
            return _render_html_stack(html, path, title=title, **kw)
        if title:
            return _render_html_table(html, path, title=title)
        return _render_html_table(html, path)
    if isinstance(html, (list, tuple)):
        html = ''.join(html)
    imgkit.from_string(html, path)
    return path

sv = Service('daidao', bundle='daidao', help_='''
'''.strip())


DAIDAO_DB_PATH = os.path.expanduser('~/.hoshino/daidao.db')
DAIDAO_jpg_PATH = os.path.expanduser('~/.hoshino/')
SUPERUSERS = config.SUPERUSERS
GroupID_ON = True #当GO版本为0.94fix4以上时，允许从群内发起私聊（即使用管理员身份强制私聊，不需要对方主动私聊过），如果低于该版本请不要开启
NOprivate = True #全局开关，启用后，不再尝试私聊，也不会在群内发送“私聊失败”等消息，仅做记录使用，降低机器人冻结风险。
yesprivate = {}#上面填了True 的情况下，还想开私聊的白名单群（留给想只给自己群用的），按逗号隔开
jindu_bt_color="#2b4490"#进度表标题颜色，不懂？百度颜色表
jindu_bg_color="#48a6fb"#进度表表格 背景颜色
jindu_wz_color="#fff"#进度表表格 文字颜色
jindu_bk_color="#181d4b"#进度表表格 边框颜色
'''黑白风格
jindu_bt_color="#2b4490"#进度表标题颜色
jindu_bg_color="#3e4145"#进度表表格 背景颜色
jindu_wz_color="#fffffb"#进度表表格 文字颜色
jindu_bk_color="#d3d7d4"#进度表表格 边框颜色
'''
YOBOT_DIR_CANDIDATES = ('yobot_remix-stable', 'yobot')


def _pick_yobot_dir():
    """自动定位 yobot 客户端目录，兼容 yobot / yobot_remix-stable 两种安装。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for name in YOBOT_DIR_CANDIDATES:
        base = os.path.abspath(os.path.join(here, '..', name, 'yobot', 'src', 'client'))
        if os.path.isdir(base):
            return base
    return None


def get_db_path():
    """返回 yobot 数据库路径；兼容 yobotdata.db / yobotdata_new.db。"""
    base = _pick_yobot_dir()
    if not base:
        return None
    data_dir = os.path.join(base, 'yobot_data')
    for fname in ('yobotdata_new.db', 'yobotdata.db'):
        p = os.path.join(data_dir, fname)
        if os.path.isfile(p) and os.access(p, os.R_OK):
            return p
    return None


def get_web_address():
    base = _pick_yobot_dir()
    if not base:
        return None
    config_path = os.path.join(base, 'yobot_data', 'yobot_config.json')
    if not os.path.isfile(config_path):
        return None
    with open(config_path, 'r', encoding='utf8') as fp:
        yobot_config = json.load(fp)
    website_suffix = str(yobot_config["public_basepath"])
    port = str(hoshino.config.PORT)
    return "http://127.0.0.1" + ":" + port + website_suffix


def _hp(challenge):
    """yobot 新接口把 health_ramain 修正为 health_remain，这里两种都认。"""
    if 'health_remain' in challenge:
        return challenge['health_remain']
    return challenge.get('health_ramain', 0)


_CFG_CACHE = {'mtime': None, 'data': None}


def _load_yobot_config():
    """只读加载 yobot_config.json，按 mtime 缓存，改了自动重读。"""
    base = _pick_yobot_dir()
    if not base:
        return None
    path = os.path.join(base, 'yobot_data', 'yobot_config.json')
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    if _CFG_CACHE['mtime'] != mtime:
        try:
            with open(path, 'r', encoding='utf8') as fp:
                _CFG_CACHE['data'] = json.load(fp)
            _CFG_CACHE['mtime'] = mtime
        except Exception:
            return _CFG_CACHE['data']
    return _CFG_CACHE['data']


def _level_by_cycle(cfg, cycle, server):
    """复刻 yobot 的 _level_by_cycle：周目落在哪一段，就用第几阶段的血量。"""
    levels = (cfg.get('level_by_cycle') or {}).get(server, [])
    if not levels:
        return 0
    if cycle < levels[0][0]:      # 周目 0 或负数：按第一阶段算
        return 0
    level = 0
    for lv in levels:
        if cycle >= lv[0] and cycle <= lv[1]:
            return level
        level += 1
    return level - 1              # 超出最后一段：按最后一段算，不能返回 len




def _advance_boss(cfg, server, cycle, boss):
    """最后一刀把 BOSS 打死（剩余 0）时，下一次遇到的是同一号的下一个周目。

    1~5 号是并行挑战、不按顺序：39 的 5 号收掉会冒出 40 的 5 号，
    这时 39 的 1/3/4 号还在场上。所以号不变，只把周目 +1。
    """
    try:
        return int(cycle) + 1, int(boss)
    except Exception:
        return int(cycle or 1), int(boss or 1)


def _full_hp(gid, boss_num=None, cycle=None):
    """当前 BOSS 的满血值。

    旧接口的 now_full_health = bossinfo[服务器][阶段][boss号-1]，
    也就是 yobot_config 里配的血量；statistics/api 不再返回，这里补回来。
    注意不能拿 clan_group.now_cycle_boss_health —— 那是剩余血量。
    """
    cfg = _load_yobot_config()
    if not cfg:
        return 0
    server, boss, _cyc = 'cn', boss_num, cycle
    try:
        conn = sqlite3.connect('file:%s?mode=ro' % str(DB_PATH).replace('\\', '/'), uri=True)
        row = conn.execute(
            'select game_server, boss_cycle from clan_group where group_id=?', (int(gid),)
        ).fetchone()
        if boss is None:
            r2 = conn.execute(
                'select boss_num from clan_challenge where gid=? order by cid desc limit 1',
                (int(gid),)
            ).fetchone()
            boss = r2[0] if r2 else 1
        conn.close()
        if row:
            server = row[0] or 'cn'
            if _cyc is None:
                _cyc = int(row[1] or 1)
    except Exception:
        pass
    try:
        stage = _level_by_cycle(cfg, int(_cyc or 1), server)
        return int(cfg['boss'][server][stage][int(boss) - 1])
    except Exception:
        return 0


def _yi(n):
    """按「亿」显示，0 单独处理。"""
    try:
        n = float(n)
    except Exception:
        return '—'
    return '%.2f 亿' % (n / 1e8) if n else '—'


async def get_boss_rows(gid):
    """五只 BOSS 各取自己最新的一刀，返回 [周目, 号, 当前血量, 满血, 剩余%]。

    不能只取「最后一刀」——五只是并行的，最后一刀只代表其中一只；
    也不能假设都在同一个周目（39 的 5 号打死后会冒出 40 的 5 号）。
    """
    data = await _fetch_statistics(gid)
    if not data:
        return []
    cfg = _load_yobot_config()
    if not cfg:
        return []
    server = await get_group_sv(gid)
    latest = {}
    for ch in (data.get('challenges') or []):
        bn = ch.get('boss_num')
        if bn is None:
            continue
        key = (ch.get('challenge_pcrdate') or 0,
               ch.get('challenge_pcrtime') or 0,
               ch.get('cid') or 0)
        if bn not in latest or key > latest[bn][0]:
            latest[bn] = (key, ch)
    rows = []
    for bn in range(1, 6):
        if bn not in latest:
            continue
        ch = latest[bn][1]
        cy = ch.get('cycle') or 1
        hp = _hp(ch)
        full = _full_hp(gid, boss_num=bn, cycle=cy)
        if hp and full:
            pct = '%.0f%%' % (hp * 100.0 / full)
        else:
            pct = '—'
        rows.append(['%d 周目' % cy, '%d 号' % bn,
                     '已击杀' if hp == 0 else _yi(hp), _yi(full), pct])
    return rows


def _sl_map(gid):
    """statistics/api 的 members 只有 nickname/qqid，sl 从 clan_member 只读补回来。"""
    out = {}
    try:
        conn = sqlite3.connect('file:%s?mode=ro' % str(DB_PATH).replace('\\', '/'), uri=True)
        for qqid, slot in conn.execute(
            'select qqid, last_save_slot from clan_member where group_id=?', (int(gid),)
        ):
            out[int(qqid)] = slot
        conn.close()
    except Exception:
        pass
    return out


async def get_group_sv(gid):
    """原版直接调用未定义的 get_group_sv，这里补上：优先读库，失败按国服。"""
    try:
        conn = sqlite3.connect('file:%s?mode=ro' % str(DB_PATH).replace('\\', '/'), uri=True)
        row = conn.execute(
            'select game_server from clan_group where group_id=?', (int(gid),)
        ).fetchone()
        conn.close()
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    return 'cn'


yobot_url = get_web_address()
if not yobot_url:
    yobot_url = '' #如果非hoshino插件版请填写yobot_config上的链接
    # 获取主页地址：在群内向bot发送指令“手册”，复制bot发送的链接地址，删除末尾的manual/后即为主页地址
    # 例:https://域名/目录/或http://IP地址:端口号/目录/,注意不要漏掉最后的斜杠！

DB_PATH = get_db_path()
if not DB_PATH:
    DB_PATH = ''
    # 例：C:/Hoshino/hoshino/modules/yobot/yobot/src/client/yobot_data/yobotdata.db
    # 注意斜杠方向！！！
    #
Version = '0.8.2'  
# 检查客户端版本

async def get_user_card(bot, group_id, user_id):
    mlist = await bot.get_group_member_list(group_id=group_id)
    for m in mlist:
        if m['user_id'] == user_id:
            return m['card'] if m['card']!='' else m['nickname']
    return str(user_id)


def get_apikey(gid:str) -> str:
    """只读取 apikey。读不到返回 None（不要空串，免得拼出 code=12 的 URL）。"""
    try:
        conn = sqlite3.connect('file:%s?mode=ro' % str(DB_PATH).replace('\\', '/'), uri=True)
        try:
            row = conn.execute(
                'select apikey from clan_group where group_id=?', (int(gid),)
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    return row[0] if row else None

class RecordDAO:
    def __init__(self, db_path):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._create_table()

    def connect(self):
        return sqlite3.connect(self.db_path)

    def _create_table(self):
        with self.connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS limiter"
                "(key TEXT NOT NULL, num INT NOT NULL, date INT, PRIMARY KEY(key))"
            )

    def exist_check(self, key):
        try:
            key = str(key)
            with self.connect() as conn:
                conn.execute("INSERT INTO limiter (key,num,date) VALUES (?, 0,-1)", (key,), )
            return
        except:
            return

    def get_num(self, key):
        self.exist_check(key)
        key = str(key)
        with self.connect() as conn:
            r = conn.execute(
                "SELECT num FROM limiter WHERE key=? ", (key,)
            ).fetchall()
            r2 = r[0]
        return r2[0]

    def clear_key(self, key):
        key = str(key)
        self.exist_check(key)
        with self.connect() as conn:
            conn.execute("UPDATE limiter SET num=0 WHERE key=?", (key,), )
        return

    def increment_key(self, key, num):
        self.exist_check(key)
        key = str(key)
        with self.connect() as conn:
            conn.execute("UPDATE limiter SET num=num+? WHERE key=?", (num, key,))
        return

    def get_date(self, key):
        self.exist_check(key)
        key = str(key)
        with self.connect() as conn:
            r = conn.execute(
                "SELECT date FROM limiter WHERE key=? ", (key,)
            ).fetchall()
            r2 = r[0]
        return r2[0]

    def set_date(self, date, key):
        self.exist_check(key)
        key = str(key)
        with self.connect() as conn:
            conn.execute("UPDATE limiter SET date=? WHERE key=?", (date, key,), )
        return
db = RecordDAO(DAIDAO_DB_PATH)







class DAICounter:
    def __init__(self):
        os.makedirs(os.path.dirname(DAIDAO_DB_PATH), exist_ok=True)
        self._create_Beidai()
        self._create_BCD()
        self._create_ZZ()
        self._create_GS()
        self._create_SHB()

    def _connect(self):
        return sqlite3.connect(DAIDAO_DB_PATH)

#被代刀部分
    def _create_Beidai(self):
        try:
            self._connect().execute('''CREATE TABLE IF NOT EXISTS BEIDAI
                          (GID             INT    NOT NULL,
                           UID           INT    NOT NULL,
                           ID           INT    NOT NULL,
                           ZHOU           INT    NOT NULL,
                           HAO         INT    NOT NULL,
                           PRIMARY KEY(GID, UID));''')
        except:
            raise Exception('创建被代刀表发生错误')

    def _get_Daidao_owner(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ID FROM BEIDAI WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找代刀归属发生错误')
    
    def _get_Daidao_ZHOU(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ZHOU FROM BEIDAI WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找代刀归属发生错误')
    
    def _get_Daidao_HAO(self, gid, uid):
        try:
            r = self._connect().execute("SELECT HAO FROM BEIDAI WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找代刀归属发生错误')

    def _set_DAIDAO_owner(self, gid, id, uid,zhou, hao):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO BEIDAI (GID, ID, UID, ZHOU, HAO) VALUES (?, ?, ?, ?, ?)",
                (gid, id, uid, zhou, hao),
            )

    def _delete_DAIDAO_owner(self, gid, uid):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM BEIDAI  WHERE GID=? AND UID=?",
                (gid, uid),
            )
#补偿刀部分
    def _create_BCD(self):
        try:
            self._connect().execute('''CREATE TABLE IF NOT EXISTS BCD
                          (GID             INT    NOT NULL,
                           UID           INT    NOT NULL,
                           DATA           NTEXT    NOT NULL,
                           PRIMARY KEY(GID, UID));''')
        except:
            raise Exception('创建补偿刀表发生错误')

    def _get_Weidao_owner(self, gid, uid):
        try:
            r = self._connect().execute("SELECT NUM FROM BCD WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找代刀归属发生错误')
    
    def _set_BC_owner(self, gid, uid, data):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO BCD (GID, UID, DATA) VALUES (?, ?, ?)",
                (gid, uid, data),
            )
    def _get_BC(self, gid, uid):
        try:
            r = self._connect().execute("SELECT DATA FROM BCD WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找助战归属发生错误')
    #移除补偿刀
    def _delete_BC(self, gid, uid):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM BCD WHERE GID=? AND UID=?",
                (gid, uid),
            )    

    def _get_uid_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM BEIDAI WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')

    def _get_BC_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM BCD WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')
    


#助战部分
    def _create_ZZ(self):
        try:
            self._connect().execute('''CREATE TABLE IF NOT EXISTS ZZ
                          (GID             INT    NOT NULL,
                           UID           INT    NOT NULL,
                           ZZ            NTEXT   NOT NULL,
                           NUM           INT    NOT NULL,
                           PRIMARY KEY(GID, UID));''')
        except:
            raise Exception('创建锁助战表发生错误')

    def _get_ZZ_Suo(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ZZ FROM ZZ WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找助战归属发生错误')
            
    def _get_ZZ_Suo_list(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ZZ FROM ZZ WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找助战归属发生错误')
            
    def _set_ZZ_owner(self, gid, uid, ZZ, num=1):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ZZ (GID, UID, ZZ, NUM) VALUES (?, ?, ?,?)",
                (gid, uid, ZZ, num),
            )

    def _delete_ZZ_Suo(self, gid, uid):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM ZZ  WHERE GID=? AND UID=?",
                (gid, uid),
            )
#挂树部分
    def _create_GS(self):
        try:
            self._connect().execute('''CREATE TABLE IF NOT EXISTS GS
                          (GID             INT    NOT NULL,
                           UID           INT    NOT NULL,
                           HOUR            NTEXT   NOT NULL,
                           MIN           INT    NOT NULL,
                           ID           INT    NOT NULL,
                           LY        NTEXT   NOT NULL,
                           PRIMARY KEY(GID, UID));''')
        except:
            raise Exception('创建挂树表发生错误')

    def _get_GS_Hour(self, gid, uid):
        try:
            r = self._connect().execute("SELECT HOUR FROM GS WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树时间发生错误')
    
    def _get_GS_MIN(self, gid, uid):
        try:
            r = self._connect().execute("SELECT MIN FROM GS WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树时间发生错误')

    def _get_GS_id(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ID FROM GS WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树归属发生错误')
    def _get_GS_ly(self, gid, uid):
        try:
            r = self._connect().execute("SELECT LY FROM GS WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树归属发生错误')
            
    def _set_GS_owner(self, gid, uid, Hour, Min, id ,ly):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO GS (GID, UID, HOUR, MIN ,ID,LY) VALUES (?, ?, ?, ?, ?, ?)",
                (gid, uid, Hour, Min, id,ly),
            )

    def _delete_GS(self, gid, uid):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM GS  WHERE GID=? AND UID=?",
                (gid, uid),
            )
#暂停伤害部分
    def _create_SHB(self):
        try:
            self._connect().execute('''CREATE TABLE IF NOT EXISTS SHB
                          (GID             INT    NOT NULL,
                           UID           INT    NOT NULL,
                           ID           INT    NOT NULL,
                           SH           NTEXT    NOT NULL,
                           PRIMARY KEY(GID, UID));''')
        except:
            raise Exception('创建挂树表发生错误')

    def _get_SHB_SH(self, gid, uid):
        try:
            r = self._connect().execute("SELECT SH FROM SHB WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树时间发生错误')
    
    def _get_SHB_ID(self, gid, uid):
        try:
            r = self._connect().execute("SELECT ID FROM SHB WHERE GID=? AND UID=?", (gid, uid)).fetchone()
            return 0 if r is None else r[0]
        except:
            raise Exception('查找挂树时间发生错误')

    def _set_SH_owner(self, gid, uid, id, sh):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO SHB (GID, UID, ID, SH) VALUES (?, ?, ?, ?)",
                (gid, uid, id, sh),
            )

    def _delete_SH(self, gid, uid):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM SHB  WHERE GID=? AND UID=?",
                (gid, uid),
            )    
#获取列表部分    
    def _get_SH_uid_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM SHB WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')

    def _get_GS_uid_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM GS WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')

    def _get_DD_uid_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM BEIDAI WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')

    def _get_ZZ_uid_list(self, gid):
        try:
            r = self._connect().execute("SELECT DISTINCT(UID) FROM ZZ WHERE GID=? ", (gid,)).fetchall()
            return [u[0] for u in r] if r else {}
        except:
            raise Exception('查找uid表发生错误')

    
        
@sv.on_rex(r'^(代刀中?|开始代刀) ?$')
async def kakin(bot, ev: CQEvent):
    dai = DAICounter()
    gid = ev.group_id
    count = 0
    fail = 0
    user_card = await get_user_card(bot, ev.group_id, ev.user_id)
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            owner = dai._get_Daidao_owner(gid,uid)
            if owner ==0:
                daoz= await get_daoz(gid)
                if not daoz:
                    await bot.send(ev, 'yobot 接口没通：群没登记 / apikey 不对 / 会战没开，去 yobot 后台看一眼')
                    return
                Zhou = daoz[0]
                Hao = daoz[1]
                HP = daoz[2]
                if HP == 0:
                    Hao += 1
                    if Hao == 6:
                        Hao = 1
                        Zhou +=1
                dai._set_DAIDAO_owner(gid,ev.user_id,uid,Zhou,Hao)
                if not NOprivate or gid in yesprivate:
                    try:
                        if GroupID_ON == True:
                            await bot.send_private_msg(user_id=int(uid),group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})正在为您代刀，请勿登录！本次代刀发起是在{Zhou}周目{Hao}号BOSS！')
                        else:
                            await bot.send_private_msg(user_id=int(uid), message=f'您好~代刀手{user_card}({ev.user_id})正在为您代刀，请勿登录！本次代刀发起是在{Zhou}周目{Hao}号BOSS！')
                        count += 1
                    except:
                        await bot.send(ev, '发送私聊代刀消息时发生错误，该用户可能没有私聊过机器人（但代刀正常记录，若机器人是管理员，则消息已正常发出）')
                        fail += 1
                else:
                    sv.logger.info('已记录代刀')
            else:
                zhou = dai._get_Daidao_ZHOU(gid,uid)
                hao = dai._get_Daidao_HAO(gid,uid)
                user_card = await get_user_card(bot, ev.group_id, owner)
                user_card2 = await get_user_card(bot, ev.group_id, uid)
                await bot.send(ev, f'{user_card2}在{zhou}周目{hao}号BOSS由{user_card}发起了代刀，无法重复代刀')
    if count and not NOprivate or gid in yesprivate:
        if fail:
            await bot.send(ev, f"{user_card}开始代刀！已私聊通知{count}位用户！{fail}位用户通知失败！")
        else:
            await bot.send(ev, f"{user_card}开始代刀！已私聊通知{count}位用户！")
    if NOprivate:
        await bot.send(ev, f"{user_card}开始代刀！")
    
    
@sv.on_rex(r'^报刀 ?\d+ ?$')
async def baodao(bot, ev: CQEvent):
    dai = DAICounter()
    gid = ev.group_id
    num = 0
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            dai._delete_DAIDAO_owner(gid,uid)
            dai._delete_ZZ_Suo(gid,uid)
            dai._delete_GS(gid,uid)
            dai._delete_SH(gid,uid)
            user_card = await get_user_card(bot, ev.group_id, ev.user_id)
            num += 1
            if not NOprivate or gid in yesprivate:
                try:
                    if GroupID_ON == True:
                        await bot.send_private_msg(user_id=int(uid),group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})已经为您代刀完毕!')
                    else:
                        await bot.send_private_msg(user_id=int(uid),message=f'您好~代刀手{user_card}({ev.user_id})已经为您代刀完毕!')
                    await bot.send(ev, f"{user_card}代刀结束！已私聊通知该用户！")
                except:
                    await bot.send(ev, '发送私聊代刀消息时发生错误，该用户可能没有私聊过机器人（但代刀正常记录，若机器人是管理员，则消息已正常发出）')
            else:
                await bot.send(ev, f"{user_card}代刀结束！")
    if num == 0:
        uid = ev.user_id
        dai._delete_DAIDAO_owner(gid,uid)
        dai._delete_GS(gid,uid)
        dai._delete_SH(gid,uid)
        dai._delete_ZZ_Suo(gid,uid)
        
@sv.on_rex(r'^查询代刀 ?$')
async def search_kakin(bot, ev: CQEvent):
        dai = DAICounter()
        gid = ev.group_id
        num = 0
        for m in ev.message:
          if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            owner = dai._get_Daidao_owner(gid,uid)
            if owner == 0:
                user_card = await get_user_card(bot, ev.group_id, uid)
                await bot.send(ev, f"{user_card}的账号未在代刀状态！您可确认后登录！")
            else:
                zhou = dai._get_Daidao_ZHOU(gid,uid)
                hao = dai._get_Daidao_HAO(gid,uid)
                user_card = await get_user_card(bot, ev.group_id, owner)
                user_card2 = await get_user_card(bot, ev.group_id, uid)
                await bot.send(ev, f'{user_card2}在{zhou}周目{hao}号BOSS由{user_card}发起了代刀，请小心顶号！')
            num += 1
        if num == 0:
          uid = ev.user_id
          user_card = await get_user_card(bot, ev.group_id, uid)
          owner = dai._get_Daidao_owner(gid,uid)
          if owner == 0:
            user_card = await get_user_card(bot, ev.group_id, uid)
            await bot.finish(ev, f"您的账号未在代刀状态！您可确认后登录！")
          else:
            zhou = dai._get_Daidao_ZHOU(gid,uid)
            hao = dai._get_Daidao_HAO(gid,uid)
            user_card = await get_user_card(bot, ev.group_id, owner)
            user_card2 = await get_user_card(bot, ev.group_id, uid)
            await bot.send(ev, f'您的账号在{zhou}周目{hao}号BOSS由{user_card}发起了代刀，请小心顶号！')
        
@sv.on_rex(r'^尾刀$')
async def weidao(bot, ev: CQEvent):
    dai = DAICounter()
    gid = ev.group_id
    if not await _api_ok(bot, ev, gid):
        return
    daoz= await get_daoz(gid)
    Zhou = daoz[0]
    Hao = daoz[1]
    num = 0
    #kill = 0
    umlist = dai._get_SH_uid_list(gid)
    if umlist !=0:
        msgSH = "暂停的下来吧:\n"
        for s in range(len(umlist)):
            uid = int(umlist[s])
            dai._delete_SH(gid,uid)
            msgSH += f"[CQ:at,qq={uid}]"
        if msgSH != "暂停的下来吧:\n":
            await bot.send(ev, msgSH)
    umlist = dai._get_GS_uid_list(gid)
    if umlist !=0:
        msgGS = "挂树的下来吧:\n"
        for s in range(len(umlist)):
            uid = int(umlist[s])
            dai._delete_GS(gid,uid)
            msgGS += f"[CQ:at,qq={uid}]"
        if msgGS != "挂树的下来吧:\n":
            await bot.send(ev, msgGS)
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            user_card = await get_user_card(bot, ev.group_id, ev.user_id)
            dai._delete_DAIDAO_owner(gid,uid)
            dai._delete_ZZ_Suo(gid,uid)
            uid = int(m.data['qq'])
            data = str(f'在{Zhou}周目{Hao}号BOSS收尾，代刀手为{user_card}')
            dai._set_BC_owner(gid,uid,data)
            num += 1
            if not NOprivate or gid in yesprivate:
                try:
                    if GroupID_ON == True:
                        await bot.send_private_msg(user_id=int(uid), group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})已经为您代刀完毕!(您是尾刀，请关注群消息)')
                    else:
                        await bot.send_private_msg(user_id=int(uid), message=f'您好~代刀手{user_card}({ev.user_id})已经为您代刀完毕!(您是尾刀，请关注群消息)')
                    await bot.send(ev, f"{user_card}代刀结束！已私聊通知该用户！补偿刀信息已录入，请及时更新！")
                except:
                    await bot.send(ev, '发送私聊代刀消息时发生错误，该用户可能没有私聊过机器人（但代刀正常记录，若机器人是管理员，则消息已正常发出）')
            else:
                await bot.send(ev, f"{user_card}代刀结束！补偿刀信息已录入，请及时更新！")
    if num == 0:
        uid = ev.user_id
        dai._delete_DAIDAO_owner(gid,uid)
        data = str(f'在{Zhou}周目{Hao}号BOSS收尾')
        dai._set_BC_owner(gid,uid,data)
      
@sv.on_rex(r'^(?:SL|sl) *([\?？])?')
async def SLL(bot, ev: CQEvent):
    match = ev['match']
    gid = ev.group_id
    if bool(match.group(1)):
        return
    count = 0
    dai = DAICounter()
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            user_card = await get_user_card(bot, ev.group_id, ev.user_id)
            if dai._get_GS_id(gid,uid) !=0:
                dai._delete_GS(gid,uid)
            if not NOprivate or gid in yesprivate:
                try:
                    if GroupID_ON == True:
                        await bot.send_private_msg(user_id=int(uid),group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})使用了您的SL!请关注群消息！')
                    else:
                        await bot.send_private_msg(user_id=int(uid), message=f'您好~代刀手{user_card}({ev.user_id})使用了您的SL!请关注群消息！')
                except:
                    await bot.send(ev, '发送私聊代刀消息时发生错误，该用户可能没有私聊过机器人（但代刀正常记录，若机器人是管理员，则消息已正常发出）')
                count += 1
    if count:
        await bot.send(ev, f"{user_card}在代刀中使用了SL！已通知{count}位用户！")
    if NOprivate:
        await bot.send(ev, f"{user_card}在代刀中使用了SL！")
        
@sv.on_rex(r'^挂树 ?$|^挂树[：:](.*)') #这个地方match.group(1)提取留言
async def guashu(bot, ev: CQEvent):
    count = 0
    now = datetime.now(pytz.timezone('Asia/Shanghai'))
    Hour = now.hour
    Min = now.minute
    dai = DAICounter()
    gid = ev.group_id
    id = ev.user_id
    match = ev['match']
    ly = match.group(1)
    if ly == None:
        ly = '无'
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            user_card = await get_user_card(bot, ev.group_id, ev.user_id)
            dai._set_GS_owner(gid,uid,Hour,Min,id,ly)
            if not NOprivate or gid in yesprivate:
                try:
                    if GroupID_ON == True:
                        await bot.send_private_msg(user_id=int(uid),group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})在您的账号上代刀时挂树!请暂时不要登陆并关注群消息！')
                    else:
                        await bot.send_private_msg(user_id=int(uid), message=f'您好~代刀手{user_card}({ev.user_id})在您的账号上代刀时挂树!请暂时不要登陆并关注群消息！')
                except:
                    await bot.send(ev, '发送私聊代刀消息时发生错误，该用户可能没有私聊过机器人（但代刀正常记录，若机器人是管理员，则消息已正常发出）')
            count += 1
    if count:
        if not NOprivate or gid in yesprivate:
            await bot.send(ev, f"{user_card}在代刀中挂树！已通知{count}位用户！")
        else:
            await bot.send(ev, f"{user_card}在代刀中挂树！")
    else:
        uid = ev.user_id
        dai._set_GS_owner(gid,uid,Hour,Min,id,ly)
        await bot.send(ev, '已记录挂树')

@sv.on_rex(r'^取消挂树 ?$')
async def guashu_del(bot, ev: CQEvent):
    count = 0
    #id = ev.user_id
    dai = DAICounter()
    gid = ev.group_id
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            user_card = await get_user_card(bot, ev.group_id, ev.user_id)
            user_card2 = await get_user_card(bot, ev.group_id, uid)
            if dai._get_GS_id(gid,uid) !=0:
                dai._delete_GS(gid,uid)
                await bot.send(ev, f'{user_card}已取消{user_card2}的挂树状态！')
            else:
                await bot.send(ev, f'{user_card}没有挂树！')
            count += 1   
    if count:
        return
    else:
        uid = ev.user_id
        if dai._get_GS_id(gid,uid) !=0:
            dai._delete_GS(gid,uid)
            await bot.send(ev, f'已取消挂树状态！')
        else:
            await bot.send(ev, f'您没有挂树！')

@sv.on_rex(r'^(:?取消|结束)代刀 ?$')
async def quxiao(bot, ev: CQEvent):
    dai = DAICounter()
    gid = ev.group_id
    user_card = await get_user_card(bot, ev.group_id, ev.user_id)
    for m in ev.message:
        if m.type == 'at' and m.data['qq'] != 'all':
            uid = int(m.data['qq'])
            owner = dai._get_Daidao_owner(gid,uid)
            if owner !=0:
                dai._delete_DAIDAO_owner(gid,uid)
                user_card2 = await get_user_card(bot, ev.group_id, uid)
                if not NOprivate or gid in yesprivate:
                    try:
                        if GroupID_ON == True:
                            await bot.send_private_msg(user_id=int(uid),group_id=int(gid),message=f'您好~代刀手{user_card}({ev.user_id})取消了代刀！')
                        else:
                            await bot.send_private_msg(user_id=int(uid), message=f'您好~代刀手{user_card}({ev.user_id})取消了代刀！')
                        await bot.send(ev, f"{user_card}取消了为{user_card2}的代刀！已私聊通知该用户！")
                    except:
                        await bot.finish(ev, f'发送私聊取消代刀消息时发生错误，{user_card2}可能没有私聊过机器人（但取消代刀正常记录）')
                else:
                    await bot.send(ev, f"{user_card}取消了为{user_card2}的代刀！")
            else:
                await bot.finish(ev, f'{user_card2}未在代刀状态！')

@sv.on_rex(f'^暂停(:|：)(.*)$')
async def zt(bot, ev: CQEvent):
    gid = ev.group_id
    id = ev.user_id
    dai = DAICounter()
    match = ev['match']
    try:
        uid = int(ev.message[1].data['qq'])
    except:
        uid = ev.user_id
    user_card = await get_user_card(bot, ev.group_id, uid)
    num = str(match.group(2))
    if dai._get_SHB_SH(gid,uid) != 0:
        dai._set_SH_owner(gid,uid,id,num)
        await bot.finish(ev, f'您的暂停伤害已更新为{num}！')
    else:
        dai._set_SH_owner(gid,uid,id,num)
        await bot.finish(ev, f'已记录{user_card}的伤害为{num}！')

@sv.on_rex(f'^记录补偿刀(:|：)(.*)$')
async def jl(bot, ev: CQEvent):
    gid = ev.group_id
    #id = ev.user_id
    dai = DAICounter()
    match = ev['match']
    try:
        uid = int(ev.message[1].data['qq'])
    except:
        uid = ev.user_id
    user_card = await get_user_card(bot, ev.group_id, uid)
    num = str(match.group(2))
    dai._set_BC_owner(gid,uid,num)
    await bot.finish(ev, f'已记录{user_card}补偿刀{num}！')
                
async def get_user_card_dict(bot, group_id):
    mlist = await bot.get_group_member_list(group_id=group_id)
    d = {}
    for m in mlist:
        d[m['user_id']] = m['card'] if m['card']!='' else m['nickname']
    return d        

async def get_gid_dict(bot, group_id):
    mlist = await bot.get_group_list()
    d = {}
    for m in mlist:
        d[m['group_id']] = m['group_id']
    return d   

@sv.on_fullmatch('详细状态')
async def XXZT(bot, ev: CQEvent):
        user_card_dict = await get_user_card_dict(bot, ev.group_id)
        score_dict = {}
        dai = DAICounter()
        gid = ev.group_id
        now = datetime.now(pytz.timezone('Asia/Shanghai'))
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_Daidao_owner(gid,uid)
                if owner !=0:
                    Zhou = dai._get_Daidao_ZHOU(gid,uid)
                    Hao = dai._get_Daidao_HAO(gid,uid)
                    user = await get_user_card(bot, ev.group_id, owner)
                    score_dict[user_card_dict[uid]] = [Zhou,Hao,user]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg1 = '当前正在被代刀的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                msg1 += f'{i+1}. {group_ranking[i][0]} 在{group_ranking[i][1][0]}周目{group_ranking[i][1][1]}号BOSS被{group_ranking[i][1][2]}发起代刀\n'
        if msg1 == '当前正在被代刀的有:\n':
            msg1 = '当前没有人正在被代刀\n'

        score_dict = {}
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_SHB_SH(gid,uid)
                if owner !=0:
                    SH = dai._get_SHB_SH(gid,uid)
                    id = dai._get_SHB_ID(gid,uid)
                    user = await get_user_card(bot, ev.group_id, id)
                    score_dict[user_card_dict[uid]] = [SH,user]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg3 = '当前暂停的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                if group_ranking[i][0] != group_ranking[i][1][1]:
                    msg3 += f'{i+1}. {group_ranking[i][0]} 伤害：{group_ranking[i][1][0]} 刀手：{group_ranking[i][1][1]}\n'
                else:
                    msg3 += f'{i+1}. {group_ranking[i][0]} 伤害：{group_ranking[i][1][0]}\n'
        if msg3 == '当前暂停的有:\n':
            msg3 = '当前没有人成刀暂停\n'

        score_dict = {}
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_GS_id(gid,uid)
                if owner !=0:
                    Hour = dai._get_GS_Hour(gid,uid)
                    Min = dai._get_GS_MIN(gid,uid)
                    id = dai._get_GS_id(gid,uid)
                    ly = dai._get_GS_ly(gid,uid)
                    user = await get_user_card(bot, ev.group_id, id)
                    score_dict[user_card_dict[uid]] =  [Hour,Min,user,ly]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)

        msg4 = '当前挂树的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                if group_ranking[i][1][2] != group_ranking[i][0]:
                    msg4 += f'{i+1}. {group_ranking[i][0]} 挂树开始时间：{group_ranking[i][1][0]} 时{group_ranking[i][1][1]} 分 刀手：{group_ranking[i][1][2]},留言：{group_ranking[i][1][3]},已挂树{60*(now.hour-int(group_ranking[i][1][0]))+now.minute-int(group_ranking[i][1][1])}分钟\n'
                else:
                    msg4 += f'{i+1}. {group_ranking[i][0]} 挂树开始时间：{group_ranking[i][1][0]} 时{group_ranking[i][1][1]} 分,留言：{group_ranking[i][1][3]},已挂树{60*(now.hour-int(group_ranking[i][1][0]))+now.minute-int(group_ranking[i][1][1])}分钟\n'
        if msg4 == '当前挂树的有:\n':
            msg4 = '当前没有人挂树\n'
        msg = msg1+msg3+msg4
        await bot.send(ev, msg.strip())

@sv.on_fullmatch('查树')
async def CHASHU(bot, ev: CQEvent):
        now = datetime.now(pytz.timezone('Asia/Shanghai'))
        user_card_dict = await get_user_card_dict(bot, ev.group_id)
        score_dict = {}
        dai = DAICounter()
        gid = ev.group_id
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_GS_id(gid,uid)
                if owner !=0:
                    Hour = dai._get_GS_Hour(gid,uid)
                    Min = dai._get_GS_MIN(gid,uid)
                    id = dai._get_GS_id(gid,uid)
                    ly = dai._get_GS_ly(gid,uid)
                    user = await get_user_card(bot, ev.group_id, id)
                    score_dict[user_card_dict[uid]] =  [Hour,Min,user,ly]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg = '当前挂树的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                if group_ranking[i][1][2] != group_ranking[i][0]:
                    msg += f'{i+1}. {group_ranking[i][0]} 挂树开始时间：{group_ranking[i][1][0]} 时{group_ranking[i][1][1]} 分 刀手：{group_ranking[i][1][2]},留言：{group_ranking[i][1][3]},已挂树{60*(now.hour-int(group_ranking[i][1][0]))+now.minute-int(group_ranking[i][1][1])}分钟\n'
                else:
                    msg += f'{i+1}. {group_ranking[i][0]} 挂树开始时间：{group_ranking[i][1][0]} 时{group_ranking[i][1][1]} 分,留言：{group_ranking[i][1][3]},已挂树{60*(now.hour-int(group_ranking[i][1][0]))+now.minute-int(group_ranking[i][1][1])}分钟\n'
        if msg == '当前挂树的有:\n':
            msg = '当前没有人挂树\n'
        await bot.send(ev, msg.strip())

@sv.on_fullmatch('代刀列表')
async def DDB(bot, ev: CQEvent):
        user_card_dict = await get_user_card_dict(bot, ev.group_id)
        score_dict = {}
        dai = DAICounter()
        gid = ev.group_id
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_Daidao_owner(gid,uid)
                if owner !=0:
                    Zhou = dai._get_Daidao_ZHOU(gid,uid)
                    Hao = dai._get_Daidao_HAO(gid,uid)
                    user = await get_user_card(bot, ev.group_id, owner)
                    score_dict[user_card_dict[uid]] = [Zhou,Hao,user]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg = '当前正在被代刀的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                msg += f'{i+1}. {group_ranking[i][0]} 在{group_ranking[i][1][0]}周目{group_ranking[i][1][1]}号BOSS被{group_ranking[i][1][2]}发起代刀\n'
        if msg == '当前正在被代刀的有:\n':
            msg = '当前没有人正在被代刀'
        await bot.send(ev, msg.strip())

@sv.on_fullmatch('暂停列表')
async def ZZB(bot, ev: CQEvent):
        user_card_dict = await get_user_card_dict(bot, ev.group_id)
        score_dict = {}
        dai = DAICounter()
        gid = ev.group_id
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_SHB_SH(gid,uid)
                if owner !=0:
                    SH = dai._get_SHB_SH(gid,uid)
                    id = dai._get_SHB_ID(gid,uid)
                    user = await get_user_card(bot, ev.group_id, id)
                    score_dict[user_card_dict[uid]] = [SH,user]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg = '当前暂停的有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                if group_ranking[i][0] != group_ranking[i][1][1]:
                    msg += f'{i+1}. {group_ranking[i][0]} 伤害：{group_ranking[i][1][0]} 刀手：{group_ranking[i][1][1]}\n'
                else:
                    msg += f'{i+1}. {group_ranking[i][0]} 伤害：{group_ranking[i][1][0]}\n'
        if msg == '当前暂停的有:\n':
            msg = '当前没有人成刀暂停\n'
        await bot.send(ev, msg.strip())
    
@sv.on_fullmatch('补偿刀列表')
async def BCB(bot, ev: CQEvent):
        user_card_dict = await get_user_card_dict(bot, ev.group_id)
        score_dict = {}
        dai = DAICounter()
        gid = ev.group_id
        for uid in user_card_dict.keys():
            if uid != ev.self_id:
                owner = dai._get_BC(gid,uid)
                if owner !=0:
                    score_dict[user_card_dict[uid]] = [1,owner]
                else:
                    continue
        group_ranking = sorted(score_dict.items(),key = lambda x:x[1],reverse = True)
        msg = '当前记录的补偿刀有:\n'
        for i in range(len(group_ranking)):
            if group_ranking[i][1] != 0:
                msg += f'{i+1}. {group_ranking[i][0]} 记录了：{group_ranking[i][1][1]}\n'
        if msg == '当前记录的补偿刀有:\n':
            msg = '当前没有记录的补偿刀'
        await bot.send(ev, msg.strip())

@sv.on_fullmatch('清空代刀数据')
async def Reset(bot, ev: CQEvent):   
    if not priv.check_priv(ev, priv.ADMIN):
        await bot.finish(ev, '无权进行该操作！', at_sender=True)
    gid = ev.group_id
    dai = DAICounter()
    umlist = dai._get_uid_list(gid)
    for s in range(len(umlist)):
        uid = int(umlist[s])   
        dai._delete_DAIDAO_owner(gid,uid)
    await bot.finish(ev, '已清空正在代刀的数据！')

@sv.on_fullmatch('清空补偿数据')
async def reset(bot, ev: CQEvent):   
    if not priv.check_priv(ev, priv.ADMIN):
        await bot.finish(ev, '无权进行该操作！', at_sender=True)
    gid = ev.group_id
    dai = DAICounter()
    umlist = dai._get_BC_list(gid)
    for s in range(len(umlist)):
        uid = int(umlist[s])   
        dai._delete_BC(gid,uid)
    await bot.finish(ev, '已清空目前记录的补偿刀数据！')

@sv.scheduled_job('cron', hour ='*',)
async def clock():
    now = datetime.now(pytz.timezone('Asia/Shanghai'))
    if now.hour !=5 and now.hour !=4:
        return
    dai = DAICounter()
    bot = nonebot.get_bot()
    mlist = await bot.get_group_list()
    d = {}
    for m in mlist:
        d[m['group_id']] = m['group_id']
    value_list = list(d.values())
    for e in range(len(value_list)):
        gid = int(value_list[e])
        server = 0
        try:
            server = str(await get_group_sv(gid))
        except:
            server = "cn" #获取失败时，转而认定为国服
        if server in ("cn", "tw"):
            if not now.hour == 5: #每天5点结算
                continue
        if server == "jp":
            if not now.hour == 4: #日服每天4点结算
                continue
        umlist = dai._get_SH_uid_list(gid)  
        if umlist !=0:
            for s in range(len(umlist)):
                uid = int(umlist[s])
                dai._delete_SH(gid,uid)
        umlist = dai._get_GS_uid_list(gid)
        if umlist !=0:
            for s in range(len(umlist)):
                uid = int(umlist[s])
                dai._delete_GS(gid,uid)
        umlist = dai._get_DD_uid_list(gid)
        if umlist !=0:
            for s in range(len(umlist)):
                uid = int(umlist[s])
                dai._delete_DAIDAO_owner(gid,uid)
        umlist = dai._get_ZZ_uid_list(gid)
        if umlist !=0:
            for s in range(len(umlist)):
                uid = int(umlist[s])
                dai._delete_ZZ_Suo(gid,uid)
        umlist = dai._get_BC_list(gid)
        if umlist !=0:
            for s in range(len(umlist)):
                uid = int(umlist[s])   
                dai._delete_BC(gid,uid)



_API_CACHE = {}
_API_TTL = 3.0


async def _fetch_statistics(gid):
    """同一条命令里 get_dao/get_dai/get_daotd/get_daoz 各要一次数据。

    原来每个函数都单独请求一次接口，还把 132KB 响应写回插件目录的 data.json
    （没有任何代码读它）。这里合成一次请求、3 秒内复用，也不再写盘。

    失败一律返回 None，由调用方决定怎么提示。yobot 的 statistics/api 在
    「群没登记 / 没开 api / apikey 不对」时返回的是 HTTP 200 + 只有 code/message
    的 JSON（code=20/11/12），直接 data['challenges'] 会 KeyError 到命令无响应。
    """
    key = str(gid)
    now = _time.time()
    hit = _API_CACHE.get(key)
    if hit and now - hit[0] < _API_TTL:
        return hit[1]
    for k, v in list(_API_CACHE.items()):
        if now - v[0] > 60:
            _API_CACHE.pop(k, None)
    apikey = get_apikey(gid)
    if not apikey:
        return None
    url = f'{yobot_url}clan/{gid}/statistics/api/?apikey={apikey}'
    session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
    try:
        async with session.get(url) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except Exception:
        return None
    finally:
        await session.close()
    if not isinstance(data, dict) or data.get('code', 0) != 0:
        return None
    _API_CACHE[key] = (now, data)
    return data
async def _api_ok(bot, ev, gid):
    """接口不通时给一句人话，别让命令静默无响应。"""
    if await _fetch_statistics(gid) is None:
        await bot.send(ev, 'yobot 接口没通：群没登记 / apikey 不对 / 会战没开，去 yobot 后台看一眼')
        return False
    return True


async def get_dao(gid:str) -> str:
    data = await _fetch_statistics(gid)
    if not data:
        return {}
    challenges = data['challenges']
    dao = {}
    members = data['members']
    for member in members:
        dao[member['qqid']] = 0
    for challenge in challenges:
        if challenge['is_continue'] == False:
            num = 1
        else:
            num = 0.5
        if _hp(challenge) == 0:
            num = 0.5
        if challenge['behalf'] == None or challenge['behalf'] == challenge['qqid']:
         try:
            dao[challenge['qqid']] += num
         except:
           dao[challenge['qqid']] = 0
           dao[challenge['qqid']] += num
        if challenge['behalf'] != None:
            continue
    return dao

async def get_dai(gid:str) -> str:
    data = await _fetch_statistics(gid)
    if not data:
        return {}
    challenges = data['challenges']
    dai = {}
    members = data['members']
    for member in members:
        dai[member['qqid']] = 0
    for challenge in challenges:
        if challenge['is_continue'] == False:
            num = 1
        else:
            num = 0.5
        if _hp(challenge) == 0:
            num = 0.5
        if challenge['damage'] == 0:
            continue
        if challenge['behalf'] == None:
            continue
        if challenge['behalf'] != None and challenge['behalf'] != challenge['qqid']:
          try:
            dai[challenge['behalf']] += num
          except:
            dai[challenge['behalf']] = 0
            dai[challenge['behalf']] += num
    return dai

@sv.on_fullmatch('代刀表')
async def cddqk(bot,ev):
    gid = ev.group_id
    if not await _api_ok(bot, ev, gid):
      return
    try:
      dao = await get_dao(gid)
      dai = await get_dai(gid)
    except:
      return
    table = HTMLTable(caption='代刀表')
    # 表头行
    table.append_header_rows((
    ("名字", "出刀数", "代刀数", "总出刀"),))

    for qq in dai:
        try:
            name = (await bot.get_group_member_info(group_id=ev.group_id,user_id=qq))['card']
            if name == '':name = (await bot.get_group_member_info(group_id=ev.group_id,user_id=qq))['nickname']
        except:
            name = "不在群成员"
        if qq in dao:
           a=dao[qq]+dai[qq]
           if a != 0:
            table.append_data_rows(((name,str(dao[qq]), str(dai[qq]), str(dao[qq]+dai[qq])),))
        else:
           a=dai[qq]
           if a != 0:
            table.append_data_rows(((name,'0', str(dai[qq]), str(dai[qq])),))
    table.caption.set_style({
    'font-size': '15px',})
    table.set_style({
    'border-collapse': 'collapse',
    'word-break': 'keep-all',
    'white-space': 'nowrap',
    'font-size': '14px',})
    table.set_cell_style({
    'width': "250px",
    'border-color': '#000',
    'border-width': '1px',
    'border-style': 'solid',
    'padding': '5px',})
    table.set_header_row_style({
    'color': '#fff',
    'background-color': '#48a6fb',
    'font-size': '18px',})
    table.set_header_cell_style({
    'padding': '15px',})


    newdao = ''

    if len(table) > 1:          # 会战刚开、还没人出刀时没有数据行
      table[1].set_cell_style({
      'padding': '8px',
      'font-size': '15px',})
    
    for row in table.iter_data_rows():
      introw = float(row[2].value)  
      if introw > 10: #看看哪些人被代的多
         row.set_style({
             'background-color': '#ffdddd',})
    body = table.to_html()
    # html的charset='UTF-8'必须加上，否则中午会乱码
    html = "<!DOCTYPE html><html><head><meta charset='UTF-8'></head><body>{0}</body></html>".format(body)
    #tb.add_row([name,str(dao[qq]), str(dai[qq]), str(dao[qq]+dai[qq])])
    try:
        _render_html_to(html, DAIDAO_jpg_PATH + 'out_daidao.jpg')
        await bot.send(ev, MessageSegment.image(f'file:///{DAIDAO_jpg_PATH}\\out_daidao.jpg'))
    except Exception as _e:
        sv.logger.error(f'图片渲染失败，降级为文字: {_e}')
        await bot.send(ev, '图片渲染组件不可用，请先看文字版列表')
    
@sv.on_prefix(["一穿二"])
async def ycr(bot, ev):
    args = ev.message.extract_plain_text().split()    
    gid = ev.group_id
    helpmsg="指令如下：\n 一穿二 剩余时间s 目标时间s boss血量 \ns可不填，w视为万，少于一万自动乘万\n例：一穿二 50 80 1000"
    if not args:
        await bot.send(ev,  '输入错误！\n'+helpmsg )       
        return
    boss_HP = {}
    if len(args) != 3:
        await bot.send(ev,  '血量要自己填（现在没有「当前BOSS」了）！\n'+helpmsg )
        return
    if len(args) == 3:
       c = args[2].replace('w', '0000').replace('W', '0000').replace('万', '0000').split(' ')
       c = float(''.join(c))
       t = args[0].strip('sS')
       tt = args[1].strip('sS')
       t = int(t)
       tt = int(tt)
       if c<10000:
         c = c*10000
       if tt < 0 or tt > 90 or t < 0 or t > 90:
           msg = "两个数据的情况下必须都为时间，可以不带s,必须在90s内" + helpmsg
           await bot.send(ev, msg)
           return
       if tt -t <= 20:
           msg = "已经满足条件,现有时间+20s"
           await bot.send(ev, msg)
           return
       bt = c - (110 - tt) * c / (90 - t)
       bt = math.ceil(bt)
       bt = formatNum(bt)
       msg = f"boss血量为{int(c)}\n当前剩余{t}s,想让此刀达到{tt}s需要垫{bt}伤害\n"
       await bot.send(ev, msg)     
       
def formatNum(num):    #伤害万位分割，如1,4567,0000
    num=str(num)
    pattern=r'(\d+)(\d{4})((,\d{4})*)'
    while True:
        num,count=re.subn(pattern,r'\1,\2\3',num)
        if count==0:
            break
    return num
    
@sv.on_prefix(["合刀"])
async def hedao(bot, ev):
    args = ev.message.extract_plain_text().split()
    boss_HP={}
    if not args:
        return
    if len(args) < 3:
        await bot.send(ev, '血量要自己填（现在没有「当前BOSS」了）：\n'
                            '合刀 剩余时间 伤害 血量\n例：合刀 150 200 300')
        return
    gid = str(ev['group_id'])
    if len(args) == 3:
        boss_HP[gid] = args[2]
    server = str(await get_group_sv(gid))
    if server == 'cn':
        bz = 20
        mode = '国服'
    else:
        bz = 20
        mode = '日/台服'
    a = float(args[0])
    b = float(args[1])
    if a < 10000:
        a = 10000 * a
    if b < 10000:
        b = 10000 * b
    c = float(boss_HP[gid])
    if c < 10000:
        c = 10000 * c
    d = int(c)
    if a>c :
        time = ((1-(c)/a)*90+bz)
        if time > 90 :
            time = (90)
        time = math.ceil(time)
        msg = f"存在可以直接收尾的刀，请确认！刀1直出可补偿{time}秒"
        await bot.send(ev, msg)
    if b>c :
        time2 = ((1-(c)/b)*90+bz)
        if time2 > 90 :
            time2 = (90)
        time2 = math.ceil(time2)
        msg = f"存在可以直接收尾的刀，请确认！刀2直出可补偿{time2}秒"
        await bot.send(ev, msg)
    if (a+b>=c):
        time = ((1-(c-a)/b)*90+bz)
        if time > 90 :
            time = (90)
        time2 = ((1-(c-b)/a)*90+bz)
        if time2 > 90 :
            time2 = (90)
        time = math.ceil(time)
        time2 = math.ceil(time2)
        msg = f"当前BOSS血量为{d}\n若1先2后，则补偿{time}秒，若2先1后，则补偿{time2}秒\n当前群为{mode}！"
        await bot.send(ev, msg)
    if (a+b<c):
        msg = f"当前BOSS血量为{d}\n这两刀打不死！"
        await bot.send(ev, msg)
        
async def get_daotd(gid:str) -> str:
     data = await _fetch_statistics(gid)
     if not data:
         return {}
     challenges = data['challenges']
     daotd = {}
     daote = {}#测试用，计算已出刀数
     members = data['members']
     n = '0'
     daots = '0'
     n = int(n)
     daotdu = []#记录补偿刀和完整刀
     daotds = [] 
     sl=False
     for challenge in challenges:
        if challenge['challenge_pcrdate'] > n:
            n = challenge['challenge_pcrdate'] #得出最近一天
     slmap = _sl_map(gid)
     for member in members:
       daote[member['qqid']] = 0
       for challenge in challenges:
          try:                                 #这里利用daote，再tryexcept找出出了刀被踢出公会(buyi)的人
           if challenge['challenge_pcrdate'] == n and member['qqid']==challenge['qqid']:
             daote[challenge['qqid']] += 1
             cdb = str(challenge['damage'])
             qqid = str(challenge['qqid'])
             ic = str(challenge['is_continue'])
             hr = str(_hp(challenge))
             cy = str(challenge["cycle"])
             bn = str(challenge["boss_num"])
             daotdu.append(cdb)
             daotdu.append(ic)
             daotdu.append(hr)
             daotdu.append(cy)
             daotdu.append(bn) 
          except:
           if challenge['challenge_pcrdate'] == n:
             cdb = str(challenge['damage'])
             qqid = str(challenge['qqid'])
             daote[qqid] += 1
             ic = str(challenge['is_continue'])
             hr = str(_hp(challenge))
             cy = str(challenge["cycle"])
             bn = str(challenge["boss_num"])
             daotds.append(cdb)
             daotds.append(ic)
             daotds.append(hr)
             daotds.append(cy)
             daotds.append(bn)
             daotds.append("???")             
             daots =challenge['qqid']                  
       if slmap.get(member['qqid'])==n:sl=True
       daotdu.append(sl) 
       daotd[member['qqid']] = daotdu             #得出字典下数组：【出刀伤害，是否为补偿刀，boss剩余血量，第几周目，几号boss】
       if daots!='0':
        daotd[daots] = daotds   
       daotdu = [] 
       daotds = []
       daots ='0'  
       sl=False        
       
     return daotd                                             
                                              
@sv.on_fullmatch('进度表')                   
async def cddqkj(bot,ev):                   #由代刀表魔改而来，思路一致：
    gid = ev.group_id
    if not await _api_ok(bot, ev, gid):
        return
    dao = await get_daotd(gid)             #get_daotd获取json,将原获取的代刀数变成获取数组,之后分析数组，靠穷举得出所有出刀可能性
    daoz = await get_daoz(gid)            #get_daoz再次读取上面获取的json,获取数组包括(当前周目,boss,剩余血量,总刀数)
    c = daoz[0]                          #未来还有可能完善的地方：json里member并没有公会里没出刀的人，所以没有这一行，意味着第一天看不到谁一刀没出
    b = daoz[1]  
    h = daoz[2]  
    hz =daoz[4] 
    daozz = daoz[3]                           
    daozs = 90 - daozz
    sl=''
    jd_caption = f'进度表 已出{daozz}刀,还剩{daozs}刀 {c}周目\n新增指令"提醒未出刀""@公会成员 想说的话"'
    table = HTMLTable(caption='')
    table.append_header_rows((
    ("名字", "第一刀", "", "第二刀", "","第三刀","","是否sl"),))
    table[0][1].attr.colspan = 2
    table[0][3].attr.colspan = 2
    table[0][5].attr.colspan = 2
    ta=table.append_header_rows
    n = 0
    for qq in dao:                                                                          #别问，问就是穷举
        try:
            name = (await bot.get_group_member_info(group_id=ev.group_id,user_id=qq))['card']
            if name == '':name = (await bot.get_group_member_info(group_id=ev.group_id,user_id=qq))['nickname']
        except:
            name = f'qq{qq}'
        n+=1
        sl = ''            # 每个成员重置，别沿用上一个人的 SL
        if len(dao[qq])==6:        
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           if dao[qq][5]==False:sl=''
           if dao[qq][5]==True:sl='用掉了'
           if dao[qq][5]=="???":sl="未知"
        if len(dao[qq])==11:
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           cybs2=f'{str(dao[qq][5])}({str(dao[qq][8])}-{str(dao[qq][9])})'
           if dao[qq][10]==False:sl=''
           if dao[qq][10]==True:sl='用掉了'
           if dao[qq][10]=="???":sl="未知"
        if len(dao[qq])==16:
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           cybs2=f'{str(dao[qq][5])}({str(dao[qq][8])}-{str(dao[qq][9])})'
           cybs3=f'{str(dao[qq][10])}({str(dao[qq][13])}-{str(dao[qq][14])})'
           if dao[qq][15]==False:sl=''
           if dao[qq][15]==True:sl='用掉了'
           if dao[qq][15]=="???":sl="未知"
        if len(dao[qq])==21:
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           cybs2=f'{str(dao[qq][5])}({str(dao[qq][8])}-{str(dao[qq][9])})'
           cybs3=f'{str(dao[qq][10])}({str(dao[qq][13])}-{str(dao[qq][14])})'
           cybs4=f'{str(dao[qq][15])}({str(dao[qq][18])}-{str(dao[qq][19])})'
           if dao[qq][20]==False:sl=''
           if dao[qq][20]==True:sl='用掉了'
           if dao[qq][20]=="???":sl="未知"
        if len(dao[qq])==26:
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           cybs2=f'{str(dao[qq][5])}({str(dao[qq][8])}-{str(dao[qq][9])})'
           cybs3=f'{str(dao[qq][10])}({str(dao[qq][13])}-{str(dao[qq][14])})'
           cybs4=f'{str(dao[qq][15])}({str(dao[qq][18])}-{str(dao[qq][19])})'
           cybs5=f'{str(dao[qq][20])}({str(dao[qq][23])}-{str(dao[qq][24])})'
           if dao[qq][25]==False:sl=''
           if dao[qq][25]==True:sl='用掉了'
           if dao[qq][25]=="???":sl="未知"
        if len(dao[qq])==31:
           cybs1=f'{str(dao[qq][0])}({str(dao[qq][3])}-{str(dao[qq][4])})'
           cybs2=f'{str(dao[qq][5])}({str(dao[qq][8])}-{str(dao[qq][9])})'
           cybs3=f'{str(dao[qq][10])}({str(dao[qq][13])}-{str(dao[qq][14])})'
           cybs4=f'{str(dao[qq][15])}({str(dao[qq][18])}-{str(dao[qq][19])})'
           cybs5=f'{str(dao[qq][20])}({str(dao[qq][23])}-{str(dao[qq][24])})'
           cybs6=f'{str(dao[qq][25])}({str(dao[qq][28])}-{str(dao[qq][29])})'
           if dao[qq][30]==False:sl=''
           if dao[qq][30]==True:sl='用掉了'
           if dao[qq][30]=="???":sl="未知"
        _rows_before = len(table)
        if len(dao[qq])==1:                                                                  #一刀都没出的懒狗
           if dao[qq][0]==False:sl=''
           if dao[qq][0]==True:sl='用掉了'
           if dao[qq][0]=="???":sl="未知"
           ta(((name,'','','','','','',sl),)) 
           table[-1][1].attr.colspan = 2
           table[-1][3].attr.colspan = 2
           table[-1][5].attr.colspan = 2

        if len(dao[qq])==6:                                                                  #共出了一刀
           if str(dao[qq][2])== '0':                                                         #第一刀是尾刀
               ta(((name,cybs1,'','','','','',sl),))
               table[-1][3].attr.colspan = 2
               table[-1][5].attr.colspan = 2
           else:                                                                             #第一刀是完整刀
               ta(((name,cybs1,'','','','','',sl),))
               table[-1][1].attr.colspan = 2
               table[-1][3].attr.colspan = 2
               table[-1][5].attr.colspan = 2
        if len(dao[qq])==11:                                                                 #共出了两刀
           if str(dao[qq][2])== '0':                                                         #1尾2补
               ta(((name,cybs1,cybs2,'','','','',sl),))
               table[-1][3].attr.colspan = 2
               table[-1][5].attr.colspan = 2
           else:                                                                             #第一刀是完整刀
             if str(dao[qq][7])== '0':                                                       #1完2尾
               ta(((name,cybs1,'',cybs2,'','','',sl),))
               table[-1][1].attr.colspan = 2
               table[-1][5].attr.colspan = 2
             else:                                                                           #1完2完
               ta(((name,cybs1,'',cybs2,'','','',sl),))
               table[-1][1].attr.colspan = 2
               table[-1][3].attr.colspan = 2
               table[-1][5].attr.colspan = 2
        if len(dao[qq])==16:                                                                 #共出了三刀
           if str(dao[qq][2])== '0':
              if str(dao[qq][12])== '0':                                                     #1尾2补3尾 
               ta(((name,cybs1,cybs2,cybs3,'','','',sl),))
               table[-1][5].attr.colspan = 2
              else:                                                                          #1尾2补3完
               ta(((name,cybs1,cybs2,cybs3,'','','',sl),))
               table[-1][3].attr.colspan = 2
               table[-1][5].attr.colspan = 2
           else:
              if str(dao[qq][7])== '0':                                                      #1完2尾3补
                ta(((name,cybs1,'',cybs2,cybs3,'','',sl),))
                table[-1][1].attr.colspan = 2
                table[-1][5].attr.colspan = 2
              else:                                                                          #1完2完3尾
                if str(dao[qq][12])== '0':
                  ta(((name,cybs1,'',cybs2,'',cybs3,'',sl),))
                  table[-1][1].attr.colspan = 2 
                  table[-1][3].attr.colspan = 2
                else:                                                                        #1完2完3完
                   ta(((name,cybs1,'',cybs2,'',cybs3,'',sl),))
                   table[-1][1].attr.colspan = 2
                   table[-1][3].attr.colspan = 2
                   table[-1][5].attr.colspan = 2
        if len(dao[qq])==21:                                                                 #共出了四刀
           if str(dao[qq][2])== '0':
              if str(dao[qq][12])== '0':                                                     #1尾2补3尾4补
               ta(((name,cybs1,cybs2,cybs3,cybs4,'','',sl),))
               table[-1][5].attr.colspan = 2
              else: 
                 if str(dao[qq][17])== '0':                                                  #1尾2补3完4尾
                   ta(((name,cybs1,cybs2,cybs3,'',cybs4,'',sl),))
                   table[-1][3].attr.colspan = 2
                 else:                                                                       #1尾2补3完4完
                     ta(((name,cybs1,cybs2,cybs3,'',cybs4,'',sl),))
                     table[-1][3].attr.colspan = 2
                     table[-1][5].attr.colspan = 2
           else:
              if str(dao[qq][7])== '0':                                                      #1完2尾3补4尾
                 if str(dao[qq][17])== '0':
                   ta(((name,cybs1,'',cybs2,cybs3,cybs4,'',sl),)) 
                   table[-1][1].attr.colspan = 2
                 else:                                                                       #1完2尾3补4完
                   ta(((name,cybs1,'',cybs2,cybs3,cybs4,'',sl),)) 
                   table[-1][1].attr.colspan = 2
                   table[-1][5].attr.colspan = 2
              else:                                                                          #1完2完3尾4补
                   ta(((name,cybs1,'',cybs2,'',cybs3,cybs4,sl),))
                   table[-1][1].attr.colspan = 2
                   table[-1][3].attr.colspan = 2
        if len(dao[qq])==26:                                                                 #共出了五刀
           if str(dao[qq][22]) == '0' and str(dao[qq][21]) == 'False':                       #1尾2补3尾4补5尾
                   ta(((name,cybs1,cybs2,cybs3,cybs4,cybs5,'',sl),))
           if str(dao[qq][22]) != '0' and str(dao[qq][21])== 'False':                        #1尾2补3尾4补5完
                   ta(((name,cybs1,cybs2,cybs3,cybs4,cybs5,'',sl),))
                   table[-1][5].attr.colspan = 2
           if str(dao[qq][12])!= '0' and str(dao[qq][11])== 'False':                         #1尾2补3完4尾5补
                   ta(((name,cybs1,cybs2,cybs3,'',cybs4,cybs5,sl),))
                   table[-1][3].attr.colspan = 2
           if str(dao[qq][2])!= '0' and str(dao[qq][1])== 'False':                           #1完2尾3补4尾5补
                   ta(((name,cybs1,'',cybs2,cybs3,cybs4,cybs5,sl),))
                   table[-1][1].attr.colspan = 2
        if len(dao[qq])==31:                                                                 #1尾2补3尾4补5尾6补
                   ta(((name,cybs1,cybs2,cybs3,cybs4,cybs5,cybs6,sl),))

        # 兜底：上面的 if 链只穷举了部分刀型组合（比如五刀全完整就一个都不命中），
        # 命中不到时补一行通用格式，否则这个人会从表里消失、整表跟着错位。
        if len(table) == _rows_before:
            _cells = [name]
            for _i in range(0, max(len(dao[qq]) - 1, 0), 5):
                _dmg, _ic, _hr, _cy, _bn = dao[qq][_i:_i + 5]
                _cells.append('%s(%s-%s)' % (_dmg, _cy, _bn))
            while len(_cells) < 7:
                _cells.append('')
            ta((tuple(_cells[:7]) + (sl,),))
        elif len(table) - _rows_before > 1:
            # 同时命中多个 if 时只留第一行，避免一个人出现两行
            del table[_rows_before + 1:]


    table.caption.set_style({
    'font-size': '30px',
    'padding':'10px 0px',
    'color':jindu_bt_color,})
    table.set_style({
    'border-collapse': 'collapse',
    'word-break': 'keep-all',
    'white-space': 'nowrap',
    'font-size': '20px',
    'margin':'auto',})
    table.set_cell_style({
    'width': '250px',
    'border-color': jindu_bk_color,
    'border-width': '1px',
    'border-style': 'solid',
    'font-size': '20px',
    'align':'center',})
    table.set_header_row_style({
    'color': jindu_wz_color,
    'background-color': jindu_bg_color,
    'font-size': '15px',})
    table.set_header_cell_style({
    'padding': '15px',})


    body = table.to_html()
    # html的charset='UTF-8'必须加上，否则中午会乱码
    html = "<!DOCTYPE html><html><head><meta charset='UTF-8'></head><body>{0}</body></html>".format(body)
    try:
        _rows = await get_boss_rows(gid)
        _items = []
        if _rows:
            def _strip(W, _r=_rows):
                _rs = []
                for _cyc, _bn, _hp, _full, _pct in _r:
                    _p = None if str(_pct).strip() in ('—', '-', '') else int(str(_pct).replace('%', ''))
                    _rs.append((_cyc, _bn, _hp, _full, _p))
                return _render_boss_strip(_rs, W)
            _items.append(_strip)
        html = _items + [html]
        _render_html_to(html, DAIDAO_jpg_PATH + 'out_jindu.jpg', title=jd_caption,
                        title_gap=0, gaps=[0])
        await bot.send(ev, MessageSegment.image(f'file:///{DAIDAO_jpg_PATH}\\out_jindu.jpg'))
    except Exception as _e:
        sv.logger.error(f'图片渲染失败，降级为文字: {_e}')
        _txt = []
        try:
            for _cyc, _bn, _hp, _full, _pct in _rows:
                _txt.append(f'{_bn}号 {_cyc}周目 {_hp} / {_full} {_pct}')
        except Exception:
            pass
        if _txt:
            await bot.send(ev, '图片渲染组件不可用，进度如下：\n' + '\n'.join(_txt))
        else:
            await bot.send(ev, '图片渲染组件不可用，请先看文字版列表')
    
async def get_boss_HP(gid:str) -> str:
    data = await _fetch_statistics(gid)
    if not data:
        return 0
    if data["challenges"]!=[]:
        _last = max(data["challenges"],
                    key=lambda c: (c.get("challenge_pcrdate") or 0,
                                   c.get("challenge_pcrtime") or 0))
        boss_hp = _hp(_last)  # 获取最后一刀的boss血量
        if boss_hp == 0:                       # 已收掉，当前打的是下一只
            _cfg = _load_yobot_config()
            _sv = await get_group_sv(gid)
            _c, _b = _advance_boss(_cfg, _sv, _last["cycle"], _last["boss_num"])
            boss_hp = _full_hp(gid, boss_num=_b, cycle=_c)
    else:
        boss_hp = _full_hp(gid, boss_num=1, cycle=1) or 6000000
    return boss_hp
        
async def get_daoz(gid:str) -> str:                  
    data = await _fetch_statistics(gid)
    if not data:
        return None
    challenges = data['challenges']
    daoz = {}  #提取每人刀数
    shuju = []#返一个数组回去包括(周目,boss,剩余血量,总刀数,完整血量）,一次性调用完
    n =0   #天
    if  data["challenges"]!=[]:
     _last = max(data["challenges"],
                 key=lambda c: (c.get("challenge_pcrdate") or 0,
                                c.get("challenge_pcrtime") or 0))
     c = _last["cycle"]          #周目
     b = _last["boss_num"]       #boss
     h = _hp(_last)  #剩余血量
     if h == 0:                                     # 已收掉，当前是下一只
      _cfg = _load_yobot_config()
      _sv = await get_group_sv(gid)
      c, b = _advance_boss(_cfg, _sv, c, b)
      h = _full_hp(gid, boss_num=b, cycle=c)
    else:
     c=1
     b=1
     h=_full_hp(gid, boss_num=b, cycle=c) or 6000000
    nfh=_full_hp(gid, boss_num=b, cycle=c)
    daozz = 0                                    #当天总刀数
    members = data['members']
    for challenge in challenges:
        if challenge['challenge_pcrdate'] > n:
            n = challenge['challenge_pcrdate'] #得出最近一天
    for member in members:
           daoz[member['qqid']] = 0
    for challenge in challenges:              #有一种情况暂不考虑：出了刀后踢出公会
      if challenge['challenge_pcrdate']==n:
        if challenge['is_continue'] == False:
            num = 1
        else:
            num = 0.5
        if _hp(challenge) == 0:
            num = 0.5
        try:           
           daoz[challenge['qqid']] += num
        except:
           daoz[challenge['qqid']]=0
           daoz[challenge['qqid']] += num     #排除一种情况：出刀后被踢了
    for qq in daoz:                     #未来还有可能完善的地方
        daozz += daoz[qq]
    shuju.append(c)
    shuju.append(b)
    shuju.append(h)
    shuju.append(daozz)
    shuju.append(nfh)
    return shuju

@sv.on_fullmatch('提醒未出刀')                   
async def txwcd(bot,ev):                   #由代刀表魔改而来，思路一致：
    gid = ev.group_id
    if not hoshino.priv.check_priv(ev, hoshino.priv.ADMIN):
        await bot.send(ev,message = '仅限管理可用',at_sender = True)
        return
    if not await _api_ok(bot, ev, gid):
        return
    dao = await get_daotd(gid)  
    msgTX = "未出完刀的来出刀了:\n"
    for qq in dao:                          #别问，问就是穷举
        if len(dao[qq])==1:
           msgTX += f"[CQ:at,qq={qq}]"            
        if len(dao[qq])==6:
           msgTX += f"[CQ:at,qq={qq}]"    
        if len(dao[qq])==11:
           msgTX += f"[CQ:at,qq={qq}]" 
        if len(dao[qq])==16:
          if str(dao[qq][2])!= '0'and str(dao[qq][7])!= '0' and str(dao[qq][12])!= '0':
             msg =''
          else:
                msgTX += f"[CQ:at,qq={qq}]"
        if len(dao[qq])==21:
          if str(dao[qq][2])!= '0'and str(dao[qq][7])!= '0': msg =''
          elif str(dao[qq][2])== '0'and str(dao[qq][7])!= '0' and str(dao[qq][17])!= '0': msg =''
          elif str(dao[qq][2])!= '0'and str(dao[qq][7])== '0' and str(dao[qq][17])!= '0': msg =''
          elif str(dao[qq][2])== '0'and str(dao[qq][7])== '0' and str(dao[qq][12])!= '0'and str(dao[qq][17])!= '0': msg =''
          else:
             msgTX += f"[CQ:at,qq={qq}]"                                
        if len(dao[qq])==26:
          if str(dao[qq][22]) == '0' and str(dao[qq][21]) == 'False': 
             msgTX += f"[CQ:at,qq={qq}]"
    await bot.send(ev, msgTX)

@sv.on_prefix(('@公会成员','提醒公会成员'))
async def change_zhanghao(bot, ev: CQEvent):
    args = ev.message.extract_plain_text()
    if args=='':
       args='公会成员来看看'
    gid = ev.group_id
    if not hoshino.priv.check_priv(ev, hoshino.priv.ADMIN):
        await bot.send(ev,message = '仅限管理可用',at_sender = True)
        return
    dao = await get_daotd(gid) 
    args = f"{args}\n"
    for qq in dao:                                                                          #别问，问就是穷举
        args += f"[CQ:at,qq={qq}]"
    await bot.send(ev, args)