import sqlite3
import bcrypt

print("=== 修复数据库用户密码 ===")

conn = sqlite3.connect('qingting.db')
cursor = conn.cursor()

password = '123456'
hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

cursor.execute('UPDATE users SET hashed_password = ?', (hashed,))
conn.commit()

cursor.execute('SELECT username, real_name, hashed_password FROM users')
rows = cursor.fetchall()
print('更新后的用户:')
for row in rows:
    print(f'{row[0]} - {row[1]}: {row[2][:30]}...')

conn.close()
print(f'\n已为 {len(rows)} 个用户更新密码为 bcrypt 格式')
