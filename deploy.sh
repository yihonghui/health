#!/bin/bash

# 青听项目 Docker 部署脚本
# 使用方法: ./deploy.sh

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# 打印带颜色的信息
print_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# 检查 Docker 是否安装
check_docker() {
    print_info "检查 Docker 安装..."
    
    if ! command -v docker &> /dev/null; then
        print_error "Docker 未安装！"
        echo "请先安装 Docker:"
        echo "  - macOS: https://docs.docker.com/docker-for-mac/install/"
        echo "  - Linux: https://docs.docker.com/engine/install/"
        echo "  - Windows: https://docs.docker.com/docker-for-windows/install/"
        exit 1
    fi

    # 兼容 docker compose v2 与 docker-compose v1
    if docker compose version &> /dev/null; then
        DOCKER_COMPOSE="docker compose"
    elif command -v docker-compose &> /dev/null; then
        DOCKER_COMPOSE="docker-compose"
    else
        print_error "未找到 docker compose 或 docker-compose！"
        exit 1
    fi
    print_info "Compose 命令: $DOCKER_COMPOSE"
    docker --version
    $DOCKER_COMPOSE version
}

# 检查 .env 文件
check_env() {
    print_info "检查环境变量文件..."
    
    if [ ! -f .env ]; then
        print_warning ".env 文件不存在，创建示例文件..."
        cat > .env << 'EOF'
# 青听项目环境变量配置

# AI API 密钥（多 Key 逗号分隔，额度用尽自动切换）
DASHSCOPE_API_KEY=sk-你的主Key
DASHSCOPE_API_KEYS=sk-你的主Key,sk-你的备用Key

# 安全密钥（生产环境务必替换为随机值）
SECRET_KEY=请替换为随机长字符串
ENCRYPTION_KEY=请替换为Fernet生成的base64密钥

# 预置账号密码（生产环境务必替换为随机强密码，至少16位）
PRESET_PASSWORD=请替换为随机强密码

# CORS（同源部署通常无需改动）
CORS_ORIGINS=http://localhost,http://localhost:8080,https://localhost

# 运行模式（生产环境保持 production）
APP_ENV=production
DEBUG=0
EOF
        print_warning "请编辑 .env 文件，填入实际的 API 密钥和 SECRET_KEY/ENCRYPTION_KEY"
        exit 1
    fi
    
    print_info ".env 文件已找到"
}

# 生成 SSL 证书（如果不存在）
setup_ssl() {
    print_info "检查 SSL 证书..."
    
    if [ ! -f nginx/ssl/server.crt ] || [ ! -f nginx/ssl/server.key ]; then
        print_warning "SSL 证书不存在，生成自签名证书..."
        
        if [ -f generate_ssl_cert.sh ]; then
            chmod +x generate_ssl_cert.sh
            ./generate_ssl_cert.sh
        else
            print_error "generate_ssl_cert.sh 脚本不存在！"
            exit 1
        fi
    else
        print_info "SSL 证书已存在"
    fi
}

# 构建 Docker 镜像
build_image() {
    print_info "构建 Docker 镜像..."
    $DOCKER_COMPOSE build --no-cache
    print_info "镜像构建完成"
}

# 启动服务
start_services() {
    print_info "启动服务..."
    $DOCKER_COMPOSE up -d
    print_info "服务启动完成"
}

# 显示服务状态
show_status() {
    print_info "服务状态:"
    $DOCKER_COMPOSE ps
    echo ""
    print_info "查看日志: $DOCKER_COMPOSE logs -f"
    print_info "停止服务: $DOCKER_COMPOSE down"
    print_info "重启服务: $DOCKER_COMPOSE restart"
}

# 显示日志
show_logs() {
    print_info "显示服务日志（按 Ctrl+C 退出）..."
    $DOCKER_COMPOSE logs -f
}

# 主函数
main() {
    echo "========================================"
    echo "  青听项目 Docker 部署脚本"
    echo "========================================"
    echo ""
    
    # 检查 Docker
    check_docker
    echo ""
    
    # 检查环境变量
    check_env
    echo ""
    
    # 设置 SSL
    setup_ssl
    echo ""
    
    # 构建镜像
    build_image
    echo ""
    
    # 启动服务
    start_services
    echo ""
    
    # 显示状态
    show_status
    echo ""
    
    # 询问是否显示日志（非交互式环境跳过）
    if [ -t 0 ]; then
        read -p "是否查看服务日志？(y/n) " -n 1 -r
        echo ""
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            show_logs
        fi
    else
        print_info "非交互式环境，跳过日志查看。使用 '$DOCKER_COMPOSE logs -f' 手动查看。"
    fi
}

# 执行主函数
main
