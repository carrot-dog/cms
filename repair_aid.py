# -*- coding: utf-8 -*-
"""
修复spider_records表中的aid字段
从detail_url字段提取aid值并写入aid字段
"""

import re
import sys
import pymysql
from pymysql.cursors import DictCursor

# 复用b.py的数据库配置
DB_CONFIG = {
    'host': '192.168.5.240',
    'port': 3306,
    'user': 'root',
    'password': 'root',
    'database': 'meiupic',
    'charset': 'utf8mb4',
    'autocommit': True
}


def get_db_connection():
    """获取MySQL数据库连接"""
    try:
        conn = pymysql.connect(**DB_CONFIG, cursorclass=DictCursor)
        return conn
    except pymysql.Error as e:
        print(f'数据库连接失败: {e}')
        sys.exit(1)


def repair_aid_field():
    """从detail_url提取aid并写入aid字段"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 查询aid为空的所有记录
    cursor.execute(
        "SELECT id, detail_url, aid FROM spider_records WHERE aid = '' OR aid IS NULL"
    )
    records = cursor.fetchall()
    
    if not records:
        print('没有需要修复的记录')
        conn.close()
        return
    
    print(f'找到 {len(records)} 条需要修复的记录\n')
    
    success_count = 0
    skip_count = 0
    fail_count = 0
    
    for record in records:
        record_id = record['id']
        detail_url = record['detail_url']
        
        # 从URL提取aid
        m = re.search(r'aid-(\d+)', detail_url)
        if m:
            aid = m.group(1)
            try:
                cursor.execute(
                    "UPDATE spider_records SET aid = %s WHERE id = %s",
                    (aid, record_id)
                )
                print(f'[ID:{record_id}] {detail_url[:60]}... => aid:{aid}')
                success_count += 1
            except pymysql.Error as e:
                print(f'[ID:{record_id}] 更新失败: {e}')
                fail_count += 1
        else:
            print(f'[ID:{record_id}] 无法从URL提取aid: {detail_url[:60]}...')
            skip_count += 1
    
    conn.close()
    
    print(f'\n修复完成!')
    print(f'成功: {success_count} 条')
    print(f'跳过: {skip_count} 条')
    print(f'失败: {fail_count} 条')


if __name__ == '__main__':
    print('='*60)
    print('修复spider_records表中的aid字段')
    print('='*60)
    repair_aid_field()
