#!/bin/bash

# 生成自签名 SSL 证书用于开发环境
# 使用方法: ./generate_ssl_cert.sh

set -e

# 创建 SSL 目录
mkdir -p nginx/ssl

# 生成自签名证书（有效期 365 天）
echo "正在生成自签名 SSL 证书..."
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout nginx/ssl/server.key \
    -out nginx/ssl/server.crt \
    -subj "/C=CN/ST=Beijing/L=Beijing/O=Qingting/CN=localhost"

echo "SSL 证书生成完成！"
echo "证书位置: nginx/ssl/server.crt"
echo "私钥位置: nginx/ssl/server.key"
echo ""
echo "注意：这是自签名证书，浏览器会显示安全警告。"
echo "生产环境请使用 Let's Encrypt 或其他 CA 签发的证书。"
