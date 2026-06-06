# -*- coding: utf-8 -*-
"""
WNACG漫画采集上传工具
功能：从WNACG网站采集漫画图片，下载到本地，并上传到指定图库API
"""

import os
import re
import sys
import json
import time
import argparse
import traceback

import requests
import cloudscraper
import pymysql
from pymysql.cursors import DictCursor

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


# =====================================================
# 配置区
# =====================================================

# 默认栏目ID（WNACG的栏目分类，对应URL中的cate参数）
# 1=同人志汉化, 2=同人志CG画集, 3=同人志Cosplay, 5=同人志, 6=单行本, 7=杂志短篇, 9=单行本汉化, 10=杂志汉化, 12=同人志日语, 13=单行本日语, 14=杂志日语, 16=同人志English, 17=单行本English, 18=杂志English, 19=韩漫, 20=韩漫汉化, 22=3D漫画, 37=AI图集
CATE_ID = 1

# 起始页（从第几页开始采集）
START_PAGE = 1

# 结束页（采集到第几页）
END_PAGE = 10

# 每页采集数量（每页最多采集多少个漫画）
SPIDER_COUNT_PER_PAGE = 20

# 采集间隔（秒，每个漫画之间的等待时间，避免请求过快被封）
SLEEP_TIME = 10

# 是否下载图片到本地（True=下载到本地，False=不下载直接上传URL）
DOWNLOAD_LOCAL = True

# 下载目录（本地保存图片的目录）
SAVE_DIR = './downloads/'

# MySQL数据库配置
DB_CONFIG = {
    'host': '192.168.5.240',
    'port': 3306,
    'user': 'root',
    'password': 'root',
    'database': 'meiupic',
    'charset': 'utf8mb4',
    'autocommit': True
}

# API上传地址（图库的API接口地址）
API_URL = 'http://192.168.5.240/index.php?ctl=api&act=spider_import'
# 单张上传API地址
API_SINGLE_URL = 'http://192.168.5.240/index.php?ctl=api&act=upload_single'
# 默认分类ID（上传到图库时的默认分类ID）
DEFAULT_CATE_ID = 1

# WNACG栏目ID到图库分类ID的映射
# 键=WNACG栏目ID, 值=图库分类ID
CATE_MAPPING = {
    1: 2,   # 同人志 -> 汉化
    12: 3,  # 同人志 -> 日语
    16: 4,  # 同人志 -> English
    9: 6,   # 单行本 -> 汉化
    13: 7,  # 单行本 -> 日语
    17: 8,  # 单行本 -> English
    10: 10, # 杂志 -> 汉化
    14: 11, # 杂志 -> 日语
}


# =====================================================
# requests session
# =====================================================

session = cloudscraper.create_scraper(
    browser={
        'browser': 'chrome',
        'platform': 'windows',
        'mobile': False
    }
)

session.headers.update({
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    'Referer': 'https://www.wnacg05.cc/'
})


# =====================================================
# 数据库
# =====================================================

def get_db_connection():
    """获取MySQL数据库连接"""
    try:
        conn = pymysql.connect(**DB_CONFIG, cursorclass=DictCursor)
        return conn
    except pymysql.Error as e:
        print(f'数据库连接失败: {e}')
        sys.exit(1)


def init_database():
    """初始化MySQL数据库和表"""
    # 先连接到MySQL服务器（不指定数据库）
    config_without_db = {k: v for k, v in DB_CONFIG.items() if k != 'database'}
    
    try:
        # 创建数据库（如果不存在）
        temp_conn = pymysql.connect(**config_without_db)
        with temp_conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{DB_CONFIG['database']}` "
                f"DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        temp_conn.close()
        print(f'数据库已就绪: {DB_CONFIG["database"]}')
    except pymysql.Error as e:
        print(f'创建数据库失败: {e}')
        sys.exit(1)
    
    # 连接到指定数据库并创建表
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 检查表是否存在
    cursor.execute("SHOW TABLES LIKE 'spider_records'")
    
    if cursor.fetchone():
        print(f'数据表已存在: spider_records')
    else:
        print('创建新数据表: spider_records')
        cursor.execute("""
        CREATE TABLE spider_records (
            id INT AUTO_INCREMENT PRIMARY KEY,
            detail_url VARCHAR(500) NOT NULL UNIQUE COMMENT '详情页URL',
            title VARCHAR(500) DEFAULT '' COMMENT '漫画标题',
            aid VARCHAR(50) DEFAULT '' COMMENT '相册ID',
            status TINYINT DEFAULT 0 COMMENT '状态：0=未处理，1=已获取信息，2=已上传',
            upload_success TINYINT DEFAULT 0 COMMENT '上传是否成功：0=失败，1=成功',
            total_images INT DEFAULT 0 COMMENT '总图片数',
            downloaded_images INT DEFAULT 0 COMMENT '已下载图片数',
            cate_id INT DEFAULT 0 COMMENT '分类ID',
            tags TEXT COMMENT '标签',
            created_at INT COMMENT '创建时间戳',
            updated_at INT COMMENT '更新时间戳',
            INDEX idx_detail_url (detail_url),
            INDEX idx_upload_success (upload_success),
            INDEX idx_aid (aid)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='采集记录表'
        """)
        conn.commit()
    
    return conn, cursor


# 全局数据库连接
conn, cursor = init_database()

# 记录上传失败的相册信息
failed_albums = []


# =====================================================
# 修复上传失败条目
# =====================================================

def repair_failed_albums():
    """修复上传失败的条目 + 处理photos_num=0的空相册"""
    global failed_albums
    
    # ===== 第一部分：处理 photos_num=0 的空相册 =====
    print('\n' + '='*60)
    print('检查图库中 photos_num=0 的空相册...')
    print('='*60)
    
    try:
        cursor.execute(
            "SELECT a.id, a.name, a.desc, a.tags, a.cate_id "
            "FROM meu_albums a LEFT JOIN meu_photos p ON a.id = p.album_id AND p.deleted = 0 "
            "WHERE a.photos_num = 0 AND p.id IS NULL "
            "ORDER BY a.id"
        )
        empty_albums = cursor.fetchall()
    except pymysql.Error as e:
        print(f'查询空相册失败: {e}')
        empty_albums = []
    
    if empty_albums:
        print(f'找到 {len(empty_albums)} 个空相册，开始处理...')
        
        for album in empty_albums:
            album_id = album['id']
            album_name = album['name']
            album_tags = album['tags']
            album_cate_id = album['cate_id']
            
            print(f'\n处理空相册 ID:{album_id} - {album_name}')
            
            # 查找对应的采集记录
            cursor.execute(
                "SELECT id, detail_url, title, aid, cate_id, total_images "
                "FROM spider_records WHERE aid = %s",
                (str(album_id),)
            )
            record = cursor.fetchone()
            
            if record:
                detail_url = record['detail_url']
                title = record['title']
                cate_id = record['cate_id'] or album_cate_id
                
                print(f'  找到采集记录: {detail_url}')
                
                # 优先使用数据库中的aid，其次从URL提取
                wnacg_aid = record.get('aid', '') or ''
                if not wnacg_aid:
                    m = re.search(r'aid-(\d+)', detail_url)
                    wnacg_aid = m.group(1) if m else ''
                
                if not wnacg_aid:
                    print(f'  ⚠️ 无法获取WNACG aid')
                
                # 删除服务器相册
                print(f'  删除服务器空相册 ID:{album_id}')
                delete_server_album(album_id)
                
                safe_title = safe_name(title)
                cache_dir = os.path.join(SAVE_DIR, safe_title)
                
                # ===== 尝试1：使用已有缓存上传 =====
                local_files = []
                if os.path.exists(cache_dir):
                    local_files = [os.path.join(cache_dir, f) for f in os.listdir(cache_dir) if os.path.isfile(os.path.join(cache_dir, f))]
                    if local_files:
                        local_files.sort()
                        print(f'  [尝试1] 使用已有缓存，共 {len(local_files)} 张图片')
                        
                        result = upload_to_api_repair(detail_url, title, album_tags or '', local_files, cate_id, server_album_id=album_id, wnacg_aid=wnacg_aid)
                        if result:
                            # 验证服务器图片数量
                            time.sleep(2)
                            cursor.execute("SELECT aid FROM spider_records WHERE detail_url = %s", (detail_url,))
                            new_record = cursor.fetchone()
                            if new_record and new_record['aid']:
                                server_count = get_server_photos_count(int(new_record['aid']))
                                if server_count > 0:
                                    print(f'  ✅ 使用缓存上传成功，服务器图片数: {server_count}')
                                    continue  # 成功，处理下一个
                        
                        print(f'  ⚠️ 使用缓存上传失败或服务器仍为0，清除缓存重新下载...')
                        import shutil
                        shutil.rmtree(cache_dir)
                        local_files = []
                    else:
                        print(f'  [尝试1] 缓存目录为空')
                else:
                    print(f'  [尝试1] 无本地缓存')
                
                # ===== 尝试2：重新下载后上传 =====
                print(f'  [尝试2] 重新下载并上传...')
                
                # 获取图片URL
                images = get_images(wnacg_aid, detail_url)
                if not images:
                    print('  ❌ 无法获取图片URL')
                    continue
                
                local_files = download_images(detail_url, title, images)
                if not local_files:
                    print('   下载失败')
                    continue
                
                local_files.sort()
                print(f'  重新下载完成，共 {len(local_files)} 张图片')
                
                # 扫描并压缩超宽图片
                compress_large_images(local_files)
                
                # 尝试2：只使用单张上传模式
                if album_exists:
                    result = upload_to_api_single(detail_url, title, album_tags or '', local_files, cate_id, aid=wnacg_aid, album_id=album_id)
                else:
                    result = upload_to_api_single(detail_url, title, album_tags or '', local_files, cate_id, aid=wnacg_aid)
                if result:
                    print(f'  ✅ 上传成功')
                else:
                    print(f'  ❌ 上传仍失败')
            else:
                print(f'  未找到对应采集记录，直接删除空相册 ID:{album_id}')
                delete_server_album(album_id)
        
        print('\n空相册处理完成!')
    
    # ===== 第二部分：处理 upload_success=0 的失败记录 =====
    print('\n' + '='*60)
    print('检查上传失败记录...')
    print('='*60)
    
    try:
        cursor.execute(
            "SELECT id, detail_url, title, aid, cate_id, total_images, tags "
            "FROM spider_records WHERE upload_success=0 ORDER BY id"
        )
        failed_records = cursor.fetchall()
    except pymysql.Error as e:
        print(f'查询失败记录失败: {e}')
        return
    
    if not failed_records:
        print('没有需要修复的上传失败记录')
        return
    
    print(f'\n找到 {len(failed_records)} 条上传失败记录，开始修复...')
    
    for record in failed_records:
        title = record['title']
        detail_url = record['detail_url']
        aid = record['aid']
        cate_id = record['cate_id']
        total_images = record['total_images']
        tags = record['tags'] or ''
        
        print(f'\n{"="*60}')
        print(f'修复: {title}')
        print(f'URL: {detail_url}')
        print(f'原aid: {aid}')
        print(f'{"="*60}')
        
        # 优先使用数据库中的aid，其次从URL提取
        wnacg_aid = aid or ''
        if not wnacg_aid:
            m = re.search(r'aid-(\d+)', detail_url)
            wnacg_aid = m.group(1) if m else ''
        
        if not wnacg_aid:
            print(f'⚠️ 无法获取WNACG aid')
        
        safe_title = safe_name(title)
        cache_dir = os.path.join(SAVE_DIR, safe_title)
        
        # ===== 第一次尝试：使用已有缓存上传 =====
        local_files = []
        if os.path.exists(cache_dir):
            local_files = [os.path.join(cache_dir, f) for f in os.listdir(cache_dir) if os.path.isfile(os.path.join(cache_dir, f))]
            if local_files:
                local_files.sort()
                print(f'  [尝试1] 使用已有缓存，共 {len(local_files)} 张图片')
                
                # 扫描并压缩超宽图片
                compress_large_images(local_files)
                
                result = upload_to_api_repair(detail_url, title, tags, local_files, cate_id, server_album_id=aid, wnacg_aid=wnacg_aid)
                if result:
                    print(f'  ✅ 使用缓存上传成功')
                    continue  # 成功，处理下一个
                else:
                    print(f'  ⚠️ 使用缓存上传失败，清除缓存重新下载...')
                    import shutil
                    shutil.rmtree(cache_dir)
                    local_files = []
            else:
                print(f'  [尝试1] 缓存目录为空')
        else:
            print(f'  [尝试1] 无本地缓存')
        
        # ===== 第二次尝试：清除缓存后重新下载再上传 =====
        print(f'  [尝试2] 重新下载并上传...')
        
        # 获取图片URL
        images = get_images(wnacg_aid, detail_url)
        if not images:
            print('  ❌ 无法获取图片URL')
            continue
        
        local_files = download_images(detail_url, title, images)
        if not local_files:
            print('   下载失败')
            continue
        
        local_files.sort()
        print(f'  重新下载完成，共 {len(local_files)} 张图片')
        
        # 扫描并压缩超宽图片
        compress_large_images(local_files)
        
        # 尝试2：只使用单张上传模式
        album_info = get_server_album_info(aid)
        if album_info:
            result = upload_to_api_single(detail_url, title, tags, local_files, cate_id, aid=wnacg_aid, album_id=aid)
        else:
            result = upload_to_api_single(detail_url, title, tags, local_files, cate_id, aid=wnacg_aid)
        
        if result:
            print(f'  ✅ 上传成功')
        else:
            print(f'  ❌ 上传仍失败')
    
    print('\n修复完成!')


def upload_single_file_to_api(filepath):
    """上传单个文件到API"""
    filename = os.path.basename(filepath)
    try:
        with open(filepath, 'rb') as f:
            files = [('images[]', (filename, f, 'image/jpeg'))]
            r = requests.post(API_URL, data={}, files=files, timeout=60)
            if r.status_code == 200:
                result = r.json()
                return result.get('code') == 1
        return False
    except Exception as e:
        print(f'上传异常: {e}')
        return False


def now_ts():
    """获取当前时间戳"""
    return int(time.time())


def is_uploaded(detail_url):
    """检查漫画是否已上传成功"""
    try:
        cursor.execute(
            "SELECT upload_success FROM spider_records WHERE detail_url=%s", 
            (detail_url,)
        )
        row = cursor.fetchone()
        return row['upload_success'] == 1 if row else False
    except pymysql.Error as e:
        print(f'查询记录失败: {e}')
        return False


def save_record(detail_url, title='', aid='', status=0, upload_success=0, 
                total_images=0, downloaded_images=0,cate_id=0,tags=''):
    """保存或更新采集记录"""
    ts = now_ts()
    
    try:
        # 检查记录是否存在
        cursor.execute(
            "SELECT id FROM spider_records WHERE detail_url=%s", 
            (detail_url,)
        )
        
        if cursor.fetchone():
            # 更新已存在的记录
            cursor.execute("""
            UPDATE spider_records 
            SET title=%s, aid=%s, status=%s, upload_success=%s, 
                total_images=%s, downloaded_images=%s,cate_id=%s,tags=%s,updated_at=%s 
            WHERE detail_url=%s
            """, (title, aid, status, upload_success, total_images, 
                  downloaded_images,cate_id,tags, ts, detail_url))
        else:
            # 插入新记录
            cursor.execute("""
            INSERT INTO spider_records 
            (detail_url, title, aid, status, upload_success, 
             total_images, downloaded_images, cate_id,tags,created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (detail_url, title, aid, status, upload_success, 
                  total_images, downloaded_images, cate_id,tags,ts, ts))
        
        conn.commit()
    except pymysql.Error as e:
        print(f'保存记录失败: {e}')
        conn.rollback()


def reset_upload_status(detail_url=None, all_records=False):
    """重置上传状态"""
    try:
        if all_records:
            cursor.execute("UPDATE spider_records SET upload_success=0, status=0")
            print('已重置所有记录的上传状态')
        elif detail_url:
            cursor.execute(
                "UPDATE spider_records SET upload_success=0, status=0 WHERE detail_url=%s", 
                (detail_url,)
            )
            print(f'已重置记录: {detail_url}')
        conn.commit()
    except pymysql.Error as e:
        print(f'重置状态失败: {e}')
        conn.rollback()


# =====================================================
# API 交互
# =====================================================

def get_server_photos_count(album_id):
    """查询服务器相册图片数量"""
    try:
        url = f'http://192.168.5.240/index.php?ctl=api&act=get_album_photos&album_id={album_id}'
        r = requests.get(url, timeout=30)
        if r.status_code == 200:
            result = r.json()
            if result.get('code') == 1:
                return result.get('photos_num', 0)
        return 0
    except Exception as e:
        print(f'查询服务器图片数失败: {e}')
        return 0


def delete_server_album(album_id):
    """删除服务器问题相册"""
    try:
        url = f'http://192.168.5.240/index.php?ctl=api&act=delete_album&album_id={album_id}&count_match=0'
        r = requests.get(url, timeout=30)
        if r.status_code == 200:
            result = r.json()
            if result.get('code') == 1:
                print(f'✅ 服务器相册已删除: album_id={album_id}')
                return True
            else:
                print(f'❌ 删除失败: {result.get("msg")}')
                return False
        return False
    except Exception as e:
        print(f'删除服务器相册失败: {e}')
        return False


def fix_album_cover(album_id):
    """调用API修正相册封面"""
    try:
        url = f'http://192.168.5.240/index.php?ctl=api&act=fix_cover&fix=true&album_id={album_id}'
        r = requests.get(url, timeout=30)
        if r.status_code == 200:
            result = r.json()
            if result.get('code') == 1:
                data = result.get('data', {})
                albums = data.get('albums', [])
                if albums:
                    album_result = albums[0]
                    status = album_result.get('status', '')
                    message = album_result.get('message', '')
                    print(f'🖼️ 封面修正: {message}')
                else:
                    print(f'🖼️ 封面修正完成: album_id={album_id}')
                return True
            else:
                print(f'❌ 封面修正失败: {result.get("msg")}')
                return False
        return False
    except Exception as e:
        print(f'封面修正异常: {e}')
        return False


def compress_large_images(filepaths, max_width=2560):
    """扫描并压缩宽度大于max_width的图片，等比压缩到max_width"""
    try:
        from PIL import Image
    except ImportError:
        print('  ⚠️ PIL/Pillow未安装，无法压缩图片')
        return
    
    compressed_count = 0
    for filepath in filepaths:
        try:
            with Image.open(filepath) as img:
                width, height = img.size
                if width > max_width:
                    new_height = int(height * (max_width / width))
                    # 兼容新旧版本Pillow
                    if hasattr(Image, 'Resampling'):
                        resample = Image.Resampling.LANCZOS
                    else:
                        resample = Image.ANTIALIAS
                    img_resized = img.resize((max_width, new_height), resample)
                    # 保存为JPEG格式
                    if img.mode in ('RGBA', 'P'):
                        img_resized = img_resized.convert('RGB')
                    img_resized.save(filepath, 'JPEG', quality=100)
                    print(f'  📐 压缩: {os.path.basename(filepath)} ({width}x{height} → {max_width}x{new_height})')
                    compressed_count += 1
        except Exception as e:
            print(f'  ⚠️ 压缩失败: {os.path.basename(filepath)} - {e}')
    
    if compressed_count > 0:
        print(f'  共压缩 {compressed_count} 张大图')
    else:
        print(f'  所有图片尺寸均符合要求')


# =====================================================
# 网络请求
# =====================================================

def get_html(url, retry=3):
    """获取网页HTML内容"""
    for i in range(retry):
        try:
            r = session.get(url, timeout=60)
            if r.status_code == 200:
                return r.text
        except Exception as e:
            print(f'请求失败 (第{i+1}次重试): {e}')
        time.sleep(2)
    return ''


# =====================================================
# 列表页
# =====================================================

def get_album_list(page_num, cate_id, force=False):
    """获取漫画列表页"""
    url = f'https://www.wnacg05.cc/albums-index-page-{page_num}-cate-{cate_id}.html'
    print(f'列表页: {url}')
    
    html = get_html(url)
    if not html:
        print('获取列表页失败')
        return []

    soup = BeautifulSoup(html, 'lxml')
    result = []
    
    # 查找所有链接
    all_links = soup.find_all('a', href=re.compile(r'/photos-index-aid-'))
    print(f'找到 {len(all_links)} 个相册链接')
    
    for a_tag in all_links:
        href = a_tag.get('href', '')
        title = a_tag.get('title', '') or a_tag.get_text(strip=True)
        
        m = re.search(r'aid-(\d+)', href)
        if not m or not title:
            continue

        aid = m.group(1)
        full_url = 'https://www.wnacg05.cc' + href

        # 强制模式：不跳过已采集的
        if not force and is_uploaded(full_url):
            print(f'已采集跳过: {title[:50]}...')
            continue
        elif force and is_uploaded(full_url):
            print(f'强制重新采集: {title[:50]}...')

        mapped_cate_id = CATE_MAPPING.get(CATE_ID, DEFAULT_CATE_ID)
        result.append({
            'aid': aid, 
            'title': title, 
            'url': full_url, 
            'cate_id': mapped_cate_id
        })

    # 去重
    seen = set()
    new_result = []
    for item in result:
        if item['aid'] not in seen:
            seen.add(item['aid'])
            new_result.append(item)
    
    print(f'新相册: {len(new_result)} 个')
    return new_result[:SPIDER_COUNT_PER_PAGE]


# =====================================================
# 详情页
# =====================================================

def get_detail(detail_url):
    """获取漫画详情页信息"""
    html = get_html(detail_url)
    if not html:
        return {'title': '', 'tags': []}

    soup = BeautifulSoup(html, 'lxml')
    
    title = ''
    if soup.title:
        title = soup.title.text.strip()
        title = title.replace('- 紳士漫畫-專註分享漢化本子|邪惡漫畫', '').replace('- WNACG', '').strip()

    tags = []
    blacklist = ['+TAG', '標籤', '标签', 'TAG', '作者', 'author', '投稿', 'upload']
    
    for a in soup.find_all('a', href=True):
        text = a.get_text(strip=True)
        href = a.get('href', '')
        
        if not text or len(text) > 30 or text in blacklist:
            continue
            
        parent = a.find_parent()
        if parent and any(x in ' '.join(parent.get('class', [])).lower() for x in ['user', 'author', 'uwuinfo']):
            continue

        if ('search' in href.lower() or 'tag' in href.lower()) and 'f=user' not in href.lower():
            tags.append(text)

    tags = list(set(tags))
    return {'title': title, 'tags': tags}


# =====================================================
# 图片提取
# =====================================================

def get_images(aid, detail_url=''):
    """提取漫画图片URL列表"""
    if not aid:
        m = re.search(r'aid-(\d+)', detail_url)
        if m:
            aid = m.group(1)
        else:
            return []

    js_url = f'https://www.wnacg05.cc/photos-item-aid-{aid}.html'
    print(f'获取图片: {js_url}')
    
    html = get_html(js_url)
    if not html:
        return []

    images = []
    skip_words = ['logo', 'avatar', 'icon', 'banner', 'yandex', 'metrika']
    
    # 提取所有图片URL
    urls = re.findall(r'https?://[^\"\'\s]+\.(?:jpg|jpeg|png|webp)[^\"\'\s]*', html, re.IGNORECASE)
    
    for url in urls:
        if not any(w in url.lower() for w in skip_words):
            images.append(url)

    images = list(dict.fromkeys(images))
    print(f'提取到 {len(images)} 张图片')
    return images


# =====================================================
# 下载
# =====================================================

def safe_name(name):
    """生成安全的文件名"""
    name = re.sub(r'[\\/:*?"<>|]', '_', name)
    return name[:80].strip()


def download_images(detail_url, title, images):
    """下载图片到本地"""
    if not DOWNLOAD_LOCAL:
        return images

    title = safe_name(title)
    save_path = os.path.join(SAVE_DIR, title)
    os.makedirs(save_path, exist_ok=True)

    local_files = []
    total = len(images)

    for i, img in enumerate(images, 1):
        try:
            filename = os.path.basename(img.split('?')[0])
            if '.' not in filename:
                filename += '.jpg'
            filepath = os.path.join(save_path, filename)

            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                print(f'[{i}/{total}] 已存在: {filename}')
                local_files.append(filepath)
                continue

            print(f'[{i}/{total}] 下载: {img}')
            r = session.get(img, timeout=120, stream=True)
            
            if r.status_code == 200:
                with open(filepath, 'wb') as f:
                    for chunk in r.iter_content(8192):
                        if chunk:
                            f.write(chunk)
                local_files.append(filepath)
                print(f'保存成功: {filepath}')
            else:
                print(f'下载失败: {r.status_code}')

        except Exception as e:
            print(f'下载异常: {e}')

    return local_files


# =====================================================
# 上传
# =====================================================

def get_server_album_info(album_id):
    """查询服务器相册信息"""
    try:
        cursor.execute(
            "SELECT id, name, photos_num FROM meu_albums WHERE id = %s AND deleted = 0",
            (album_id,)
        )
        return cursor.fetchone()
    except pymysql.Error as e:
        print(f'查询相册信息失败: {e}')
        return None


def upload_single_file(filepath, album_id, album_name, desc, tags, cate_id, sort_order, aid=None):
    """单张图片上传到API"""
    try:
        filename = os.path.basename(filepath)
        data = {
            'album_id': str(album_id),
            'album': album_name,
            'desc': desc,
            'tags': tags,
            'cate_id': str(cate_id),
            'sort_order': str(sort_order)
        }
        
        # 传递自定义aid
        if aid is not None and int(aid) > 0:
            data['aid'] = str(aid)
        
        with open(filepath, 'rb') as f:
            files = {'image': (filename, f, 'image/jpeg')}
            r = requests.post(API_SINGLE_URL, data=data, files=files, timeout=120)
        
        if r.status_code == 200:
            try:
                result = r.json()
                if result.get('code') == 1:
                    return result.get('album_id'), True
                else:
                    print(f'❌ 上传失败: {result.get("msg")}')
                    return None, False
            except Exception as e:
                print(f'❌ JSON解析失败: {e}')
                print(f'   原始响应: {r.text[:300]}')
                return None, False
        else:
            print(f'❌ HTTP错误: {r.status_code}')
            print(f'   响应: {r.text[:300]}')
            return None, False
    except Exception as e:
        print(f'❌ 上传异常: {e}')
        return None, False


# =====================================================
# 修复模式专用上传（优先使用已有相册，不存在才创建新相册）
# =====================================================

def upload_to_api_repair(detail_url, title, tags, filepaths, cate_id=None, server_album_id=None, wnacg_aid=None):
    """修复模式上传：优先使用已有相册ID重新上传，如果相册不存在则创建新相册"""
    upload_count = len(filepaths)
    expected_aid = wnacg_aid or server_album_id
    
    # 检查服务器相册是否存在
    album_exists = False
    if server_album_id:
        album_info = get_server_album_info(server_album_id)
        if album_info:
            album_exists = True
            print(f'  发现服务器相册 ID:{server_album_id}，使用已有相册重新上传')
        else:
            print(f'  服务器相册 ID:{server_album_id} 已不存在，将尝试恢复或创建新相册')
    
    if album_exists:
        # 使用已有相册ID重新上传
        if upload_count > 1000:
            result = upload_to_api_single(detail_url, title, tags, filepaths, cate_id, aid=wnacg_aid, album_id=server_album_id)
        else:
            result = upload_to_api_batch_reupload(detail_url, title, tags, filepaths, cate_id, album_id=server_album_id, aid=wnacg_aid)
        return result
    else:
        # 相册已删除，用WNACG aid创建/恢复相册
        if upload_count > 1000:
            return upload_to_api_single(detail_url, title, tags, filepaths, cate_id, aid=wnacg_aid)
        else:
            return upload_to_api_batch(detail_url, title, tags, filepaths, cate_id, aid=wnacg_aid)


def upload_to_api_batch_reupload(detail_url, title, tags, filepaths, cate_id=None, album_id=None, aid=None):
    """批量追加上传（不创建新相册，直接追加到已有相册）"""
    global failed_albums
    
    if cate_id is None:
        cate_id = DEFAULT_CATE_ID

    tags_str = ','.join(tags) if isinstance(tags, list) else str(tags or '')

    data = {
        'album_id': str(album_id),
        'album': '',
        'desc': '',
        'tags': '',
        'cate_id': str(cate_id)
    }
    
    # 传递自定义aid
    if aid is not None and int(aid) > 0:
        data['aid'] = str(aid)
    files = []
    opened = []
    upload_count = len(filepaths)

    try:
        for fp in filepaths:
            if os.path.exists(fp) and os.path.getsize(fp) > 0:
                f = open(fp, 'rb')
                opened.append(f)
                files.append(('images[]', (os.path.basename(fp), f, 'image/jpeg')))

        if not files:
            print('无文件可上传')
            return False

        print(f'追加上传 {upload_count} 个文件到相册 ID:{album_id}...')
        r = requests.post(API_URL, data=data, files=files, timeout=300)
        print(f'状态: {r.status_code}')
        print(f'响应: {r.text[:500]}')

        if r.status_code == 200:
            try:
                result = r.json()
                if result.get('code') == 1:
                    api_album_id = result.get('album_id')
                    print(f'✅ 追加上传成功 ID:{api_album_id}')
                    
                    # 验证返回的album_id是否与期望的aid一致
                    if aid and int(aid) > 0 and str(api_album_id) != str(aid):
                        print(f'❌ album_id不匹配: 期望={aid}, 实际={api_album_id}')
                        return False
                    
                    # 查询服务器图片数量进行对比
                    time.sleep(2)
                    server_photos = get_server_photos_count(api_album_id)
                    print(f'📊 本地上传数: {upload_count} | 服务器追加后入库数: {server_photos}')
                    
                    if server_photos != upload_count:
                        print(f'❌ 数量不一致')
                        save_record(
                            detail_url, 
                            title=title, 
                            aid=str(api_album_id), 
                            status=2, 
                            upload_success=0,
                            total_images=upload_count,
                            cate_id=cate_id,
                            tags=tags_str
                        )
                        failed_albums.append({
                            'title': title,
                            'server_photos': server_photos,
                            'local_photos': upload_count
                        })
                        return False
                    else:
                        save_record(
                            detail_url, 
                            title=title, 
                            aid=str(api_album_id), 
                            status=2, 
                            upload_success=1,
                            total_images=upload_count,
                            cate_id=cate_id,
                            tags=tags_str
                        )
                        print(f'✅ 追加上传成功且数量一致')
                        fix_album_cover(api_album_id)
                        return True
                else:
                    print(f'❌ 失败: {result.get("msg")}')
            except Exception as e:
                print(f'⚠️ JSON解析失败: {e}')
                print(f'完整响应: {r.text}')
        return False
    except Exception as e:
        print(f'上传异常: {e}')
        return False
    finally:
        for f in opened:
            try:
                f.close()
            except:
                pass


def upload_to_api_single_reupload(detail_url, title, tags, filepaths, cate_id=None, album_id=None):
    """单张追加上传到已有相册（不创建新相册）"""
    global failed_albums
    
    if cate_id is None:
        cate_id = DEFAULT_CATE_ID

    tags_str = ','.join(tags) if isinstance(tags, list) else str(tags or '')
    
    filepaths = sorted(filepaths, key=lambda x: os.path.basename(x))
    upload_count = len(filepaths)
    
    if not filepaths:
        print('无文件可上传')
        return False
    
    print(f'准备追加上传 {upload_count} 个文件到相册 ID:{album_id}...')
    
    uploaded_count = 0
    
    try:
        for idx, filepath in enumerate(filepaths, 1):
            if not os.path.exists(filepath) or os.path.getsize(filepath) <= 0:
                print(f'[{idx}/{upload_count}] 文件不存在或为空，跳过')
                continue
            
            filename = os.path.basename(filepath)
            print(f'[{idx}/{upload_count}] 追加上传: {filename}')
            
            album_id_ret, success = upload_single_file(
                filepath, album_id, '', '', '', cate_id, idx
            )
            
            if success:
                uploaded_count += 1
                print(f'✅ {filename} 上传成功')
            else:
                print(f'❌ {filename} 上传失败，停止上传')
                break
            
            time.sleep(1)
        
        print(f'\n📊 追加上传完成: {uploaded_count}/{upload_count}')
        
        if album_id and album_id > 0:
            time.sleep(2)
            server_photos = get_server_photos_count(album_id)
            print(f'服务器追加后入库数: {server_photos}')
            
            if server_photos != uploaded_count:
                print(f'❌ 数量不一致')
                save_record(
                    detail_url, 
                    title=title, 
                    aid=str(album_id), 
                    status=2, 
                    upload_success=0,
                    total_images=upload_count,
                    cate_id=cate_id,
                    tags=tags_str
                )
                failed_albums.append({
                    'title': title,
                    'server_photos': server_photos,
                    'local_photos': uploaded_count
                })
                return False
            else:
                save_record(
                    detail_url, 
                    title=title, 
                    aid=str(album_id), 
                    status=2, 
                    upload_success=1,
                    total_images=upload_count,
                    cate_id=cate_id,
                    tags=tags_str
                )
                print(f'✅ 追加上传成功且数量一致')
                fix_album_cover(album_id)
                return True
        
        return False
    except Exception as e:
        print(f'上传异常: {e}')
        return False


# =====================================================
# 上传（智能选择模式）
# =====================================================

def upload_to_api_single(detail_url, title, tags, filepaths, cate_id=None, aid=None, album_id=None):
    """上传图片到API（按文件名升序逐张上传）"""
    global failed_albums
    
    if cate_id is None:
        cate_id = DEFAULT_CATE_ID

    tags_str = ','.join(tags) if isinstance(tags, list) else str(tags or '')
    
    # 按文件名升序排序
    filepaths = sorted(filepaths, key=lambda x: os.path.basename(x))
    upload_count = len(filepaths)
    
    if not filepaths:
        print('无文件可上传')
        return False
    
    print(f'准备上传 {upload_count} 个文件（按文件名升序逐张上传）...')
    
    # 如果传入了album_id，说明是追加到已有相册
    start_album_id = album_id if album_id else 0
    album_id = 0
    uploaded_count = 0
    
    try:
        for idx, filepath in enumerate(filepaths, 1):
            if not os.path.exists(filepath) or os.path.getsize(filepath) <= 0:
                print(f'[{idx}/{upload_count}] 文件不存在或为空，跳过')
                continue
            
            filename = os.path.basename(filepath)
            print(f'[{idx}/{upload_count}] 上传: {filename}')
            
            # 第一张图片创建相册或追加到已有相册
            if idx == 1:
                if start_album_id:
                    # 追加到已有相册
                    album_id = start_album_id
                    album_id_ret, success = upload_single_file(
                        filepath, start_album_id, '', '', '', cate_id, idx
                    )
                else:
                    # 创建新相册
                    album_id, success = upload_single_file(
                        filepath, 0, title, title, tags_str, cate_id, idx, aid=aid
                    )
            else:
                album_id, success = upload_single_file(
                    filepath, album_id, '', '', '', cate_id, idx
                )
            
            if success:
                uploaded_count += 1
                print(f'✅ {filename} 上传成功')
            else:
                print(f'❌ {filename} 上传失败，停止上传')
                break
            
            time.sleep(1)  # 间隔1秒，避免请求过快
        
        print(f'\n📊 上传完成: {uploaded_count}/{upload_count}')
        
        if album_id and album_id > 0:
            # 验证返回的album_id是否与期望的aid一致
            if aid and int(aid) > 0 and str(album_id) != str(aid):
                print(f'❌ album_id不匹配: 期望={aid}, 实际={album_id}，删除服务器相册...')
                delete_server_album(album_id)
                return False
            
            # 查询服务器图片数量进行对比
            time.sleep(2)
            server_photos = get_server_photos_count(album_id)
            print(f'服务器入库数: {server_photos}')
            
            if server_photos != uploaded_count:
                print(f'❌ 数量不一致，删除服务器相册...')
                delete_server_album(album_id)
                
                save_record(
                    detail_url, 
                    title=title, 
                    aid=str(album_id), 
                    status=2, 
                    upload_success=0,
                    total_images=upload_count,
                    cate_id=cate_id,
                    tags=tags_str
                )
                
                failed_albums.append({
                    'title': title,
                    'server_photos': server_photos,
                    'local_photos': uploaded_count
                })
                print(f'❌ 上传失败：{title} (服务器:{server_photos}, 本地:{uploaded_count})')
                return False
            else:
                save_record(
                    detail_url, 
                    title=title, 
                    aid=str(album_id), 
                    status=2, 
                    upload_success=1,
                    total_images=upload_count,
                    cate_id=cate_id,
                    tags=tags_str
                )
                print(f'✅ 上传成功且数量一致')
                # 修正相册封面
                fix_album_cover(album_id)
                return True
        
        return False
    except Exception as e:
        print(f'上传异常: {e}')
        return False


def upload_to_api_batch(detail_url, title, tags, filepaths, cate_id=None, aid=None):
    """上传图片到API（批量上传，适用于1000张以下）"""
    global failed_albums
    
    if cate_id is None:
        cate_id = DEFAULT_CATE_ID

    tags_str = ','.join(tags) if isinstance(tags, list) else str(tags or '')

    data = {
        'album': title, 
        'desc': title, 
        'tags': tags_str, 
        'cate_id': str(cate_id)
    }
    
    # 传递自定义aid
    if aid is not None and int(aid) > 0:
        data['aid'] = str(aid)
    files = []
    opened = []
    upload_count = len(filepaths)

    try:
        for fp in filepaths:
            if os.path.exists(fp) and os.path.getsize(fp) > 0:
                f = open(fp, 'rb')
                opened.append(f)
                files.append(('images[]', (os.path.basename(fp), f, 'image/jpeg')))

        if not files:
            print('无文件可上传')
            return False

        print(f'批量上传 {upload_count} 个文件...')
        r = requests.post(API_URL, data=data, files=files, timeout=300)
        print(f'状态: {r.status_code}')
        print(f'响应: {r.text[:500]}')

        if r.status_code == 200:
            try:
                result = r.json()
                if result.get('code') == 1:
                    api_album_id = result.get('album_id')
                    print(f'✅ 上传成功 ID:{api_album_id}')
                    
                    # 验证返回的album_id是否与期望的aid一致
                    if aid and int(aid) > 0 and str(api_album_id) != str(aid):
                        print(f'❌ album_id不匹配: 期望={aid}, 实际={api_album_id}，删除后重试...')
                        delete_server_album(api_album_id)
                        return False
                    
                    # 查询服务器图片数量进行对比
                    time.sleep(2)
                    server_photos = get_server_photos_count(api_album_id)
                    print(f'📊 本地上传数: {upload_count} | 服务器入库数: {server_photos}')
                    
                    if server_photos != upload_count:
                        # 数量不一致，标记为上传失败并删除服务器相册
                        print(f'❌ 数量不一致，删除服务器相册...')
                        delete_server_album(api_album_id)
                        
                        save_record(
                            detail_url, 
                            title=title, 
                            aid=str(api_album_id), 
                            status=2, 
                            upload_success=0,
                            total_images=upload_count,
                            cate_id=cate_id,
                            tags=tags_str
                        )
                        
                        # 记录失败信息
                        failed_albums.append({
                            'title': title,
                            'server_photos': server_photos,
                            'local_photos': upload_count
                        })
                        print(f'❌ 上传失败：{title} (服务器:{server_photos}, 本地:{upload_count})')
                    else:
                        # 数量一致，上传成功
                        save_record(
                            detail_url, 
                            title=title, 
                            aid=str(api_album_id), 
                            status=2, 
                            upload_success=1,
                            total_images=upload_count,
                            cate_id=cate_id,
                            tags=tags_str
                        )
                        print(f'✅ 上传成功且数量一致')
                        fix_album_cover(api_album_id)
                    return True
                else:
                    print(f'❌ 失败: {result.get("msg")}')
            except Exception as e:
                print(f'⚠️ JSON解析失败: {e}')
                print(f'完整响应: {r.text}')
        return False
    except Exception as e:
        print(f'上传异常: {e}')
        return False
    finally:
        for f in opened:
            try:
                f.close()
            except:
                pass


def upload_to_api(detail_url, title, tags, filepaths, cate_id=None, aid=None):
    """上传图片到API（智能选择：1000张以上用单张上传，1000张以下用批量上传）"""
    upload_count = len(filepaths)
    
    if upload_count > 1000:
        print(f'📌 图片数量 {upload_count} > 1000，使用单张逐张上传模式')
        return upload_to_api_single(detail_url, title, tags, filepaths, cate_id, aid=aid)
    else:
        print(f'📌 图片数量 {upload_count} <= 1000，使用批量上传模式')
        return upload_to_api_batch(detail_url, title, tags, filepaths, cate_id, aid=aid)


# =====================================================
# 处理单个
# =====================================================

def process_album(detail_url, cate_id=None, force=False, aid=None):
    """处理单个漫画"""
    print(f'\n{"="*60}')
    print(f'处理: {detail_url}')
    
    # 强制模式：不跳过已上传的
    if not force and is_uploaded(detail_url):
        print('已上传，跳过')
        return
    elif force and is_uploaded(detail_url):
        print('强制重新采集已上传的相册')

    # 从URL提取WNACG aid
    if aid is None:
        m = re.search(r'aid-(\d+)', detail_url)
        aid = m.group(1) if m else ''

    detail = get_detail(detail_url)
    title = detail['title']
    tags = detail['tags']

    if not title:
        print('标题为空')
        return

    print(f'标题: {title}')
    print(f'标签: {tags}')

    save_record(detail_url, title=title, aid=aid, status=1,cate_id=cate_id,tags=','.join(tags))

    images = get_images(aid, detail_url)
    if not images:
        print('无图片')
        return

    local_files = download_images(detail_url, title, images)
    if not local_files:
        print('无本地文件')
        return

    upload_to_api(detail_url, title, tags, local_files, cate_id, aid=aid)


# =====================================================
# 批量
# =====================================================

def run(force=False):
    """批量采集主函数"""
    global failed_albums
    
    print('='*60)
    print('WNACG Spider Start')
    if force:
        print('⚠️ 强制模式：将重新采集所有漫画（忽略数据库状态）')
    print(f'栏目映射: {len(CATE_MAPPING)} 个栏目, 页: {START_PAGE}-{END_PAGE}')
    print('='*60)

    failed_albums = []

    for wnacg_cate, server_cate in CATE_MAPPING.items():
        print(f'\n{"#"*60}')
        print(f'>>> 采集栏目: WNACG cate={wnacg_cate} -> 图库 cate={server_cate} <<<')
        print(f'{"#"*60}')
        
        for page in range(START_PAGE, END_PAGE + 1):
            print(f'\n>>> 第 {page} 页 <<<')
            albums = get_album_list(page, wnacg_cate, force=force)
            
            if not albums:
                print('无新相册')
                continue

            for i, album in enumerate(albums, 1):
                print(f'\n--- [{i}/{len(albums)}] ---')
                process_album(album['url'], server_cate, force=force, aid=album.get('aid'))
                if i < len(albums):
                    time.sleep(SLEEP_TIME)

    # 显示上传失败的相册信息
    print('\n' + '='*60)
    print('📋 上传失败相册汇总')
    print('='*60)
    
    if failed_albums:
        print(f'共 {len(failed_albums)} 个相册上传失败:')
        print(f'{"序号":<6} {"相册名称":<50} {"服务器图片数":<12} {"本地图片数":<12}')
        print('-'*80)
        for idx, album in enumerate(failed_albums, 1):
            print(f'{idx:<6} {album["title"][:48]:<50} {album["server_photos"]:<12} {album["local_photos"]:<12}')
    else:
        print('✅ 所有相册上传成功，无失败记录')
    
    print('='*60)
    print('\n完成!')


# =====================================================
# 参数解析
# =====================================================

def parse_args():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(description='WNACG漫画采集工具')
    parser.add_argument('--url', type=str, help='单个漫画URL')
    parser.add_argument('--cate_id', type=int, help='图库分类ID')
    parser.add_argument('--page', type=int, help='单页采集')
    parser.add_argument('--start_page', type=int, help='起始页')
    parser.add_argument('--end_page', type=int, help='结束页')
    parser.add_argument('--count', type=int, help='每页数量')
    parser.add_argument('--test', action='store_true', help='测试模式')
    parser.add_argument('--debug', action='store_true', help='查看数据库')
    parser.add_argument('--force', action='store_true', help='强制重新采集，忽略数据库中的采集状态')
    parser.add_argument('--reset', action='store_true', help='重置所有采集状态（清空数据库中的上传记录）')
    parser.add_argument('--repair', action='store_true', help='修复上传失败的条目')
    return parser.parse_args()


# =====================================================
# 主入口
# =====================================================

if __name__ == '__main__':
    print('程序启动...')
    args = parse_args()
    
    # 修复模式
    if args.repair:
        repair_failed_albums()
        conn.close()
        sys.exit(0)
    
    # 重置采集状态
    if args.reset:
        confirm = input('确定要重置所有采集状态吗？(y/N): ')
        if confirm.lower() == 'y':
            reset_upload_status(all_records=True)
        else:
            print('取消重置')
        conn.close()
        sys.exit(0)
    
    # 调试模式
    if args.debug:
        try:
            cursor.execute("SELECT COUNT(*) as total FROM spider_records")
            total = cursor.fetchone()['total']
            cursor.execute("SELECT COUNT(*) as uploaded FROM spider_records WHERE upload_success=1")
            uploaded = cursor.fetchone()['uploaded']
            print(f'数据库: 总{total}, 已上传{uploaded}')
        except pymysql.Error as e:
            print(f'查询数据库失败: {e}')
        conn.close()
        sys.exit(0)
    
    # 覆盖配置
    if args.cate_id:
        DEFAULT_CATE_ID = args.cate_id
    if args.count:
        SPIDER_COUNT_PER_PAGE = args.count
    
    # 测试模式
    if args.test and args.url:
        print('测试模式')
        m = re.search(r'aid-(\d+)', args.url)
        aid = m.group(1) if m else ''
        detail = get_detail(args.url)
        print(f'标题: {detail["title"]}')
        print(f'标签: {detail["tags"]}')
        images = get_images(aid, args.url)
        print(f'图片({len(images)}):')
        for i, img in enumerate(images[:10], 1):
            print(f'  {i}. {img}')
        conn.close()
        sys.exit(0)
    
    # 单漫画
    if args.url:
        cate_id = args.cate_id or DEFAULT_CATE_ID
        process_album(args.url, cate_id, force=args.force)
    # 单页
    elif args.page:
        cate_id = args.cate_id or DEFAULT_CATE_ID
        albums = get_album_list(args.page, force=args.force)
        for album in albums:
            process_album(album['url'], album.get('cate_id', cate_id), force=args.force, aid=album.get('aid'))
            time.sleep(SLEEP_TIME)
    # 自定义范围
    elif args.start_page or args.end_page:
        if args.start_page:
            START_PAGE = args.start_page
        if args.end_page:
            END_PAGE = args.end_page
        run(force=args.force)
    # 默认批量
    else:
        print('进入批量采集模式')
        run(force=args.force)
    
    conn.close()
    print('程序结束')
