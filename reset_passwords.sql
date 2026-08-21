-- ============================================================
-- 青听平台 - 重置所有用户密码为 123456
-- 生成时间: 2026-08-18 15:25:03
-- 说明: 此脚本使用 bcrypt 哈希，可直接导入 qingting.db
-- 使用方法: sqlite3 qingting.db < reset_passwords.sql
-- ============================================================

BEGIN TRANSACTION;

UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 1;  -- 20240101 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 2;  -- 20240102 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 3;  -- 20240103 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 4;  -- 20240104 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 5;  -- 20240105 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 6;  -- 20240106 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 7;  -- 20240107 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 8;  -- 20240108 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 9;  -- 20240109 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 10;  -- 20240110 (学生)
UPDATE users SET hashed_password = '$2b$12$gky0ADMy2X7SM1Tbdn8jZOPe3nCaxJOCYSsGB3RCJJRQZQzDr0sXO' WHERE id = 11;  -- T001 (辅导员)

COMMIT;
