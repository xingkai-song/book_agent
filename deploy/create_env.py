"""仅创建新配置。已有文件绝不覆盖，避免丢失历史个人密钥的解密能力。"""
import argparse
import base64
import os
from pathlib import Path
import secrets

parser = argparse.ArgumentParser()
parser.add_argument("--host", default="localhost")
parser.add_argument("--certs", type=Path, default=Path("deploy/certs"))
parser.add_argument("--output", type=Path, default=Path("deploy/shuban.env"))
args = parser.parse_args()
if not args.host or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-" for c in args.host):
    parser.error("host 只填写域名，不含协议、端口或路径。")
if any(c in str(args.certs) for c in "\n\r'"):
    parser.error("请检查证书路径。")
values = {
    "SHUBAN_HOSTS": args.host,
    "SHUBAN_CERT_DIR": "'" + str(args.certs.resolve()) + "'",
    "SHUBAN_BIND": "127.0.0.1:8443",
    "SHUBAN_SECRET": secrets.token_hex(48),
    "PGPASSWORD": secrets.token_hex(32),
    "SHUBAN_KEYRING": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    "SHUBAN_BGE_TOKEN": secrets.token_hex(32),
}
with os.fdopen(os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as output:
    for key, value in values.items():
        print(f"{key}={value}", file=output)
print(f"已写入 {args.output}。请单独安全备份主密钥。默认仅本机访问。")
