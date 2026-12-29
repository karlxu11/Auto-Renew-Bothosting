#!/usr/bin/env python3
"""每次运行前：拉最新 UR 订阅，逐个测 10 个 UR-US 节点出口，选第一个可用的。
选中的代理写入 .proxy_env（600，含凭证不打印），供 run_local.sh 注入 PROXY_SERVER。
沙箱 urllib 会被出口代理截断，拉订阅和测出口都走 curl 子进程。
"""
import json
import os
import subprocess
import sys
from urllib.parse import quote

import yaml

SUB_URL = os.environ.get("UR_SUB_URL", "").strip()
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".proxy_env")
TEST_URL = "http://ip-api.com/json/?fields=status,countryCode,isp,query,hosting"


def curl(args, timeout=40):
    return subprocess.run(["curl", "-sL", "--max-time", str(timeout)] + args,
                          capture_output=True, text=True, timeout=timeout + 10)


def fetch_proxies():
    if not SUB_URL:
        raise RuntimeError("未配置 UR_SUB_URL（GitHub Secret / 环境变量），拒绝继续")
    r = curl(["-A", "clash-verge/2.0", SUB_URL], timeout=30)
    if r.returncode != 0 or "proxies" not in r.stdout:
        raise RuntimeError(f"拉订阅失败 rc={r.returncode}")
    data = yaml.safe_load(r.stdout)
    return [p for p in data.get("proxies", []) if p.get("type") == "http"]


def proxy_url(p):
    auth = ""
    if p.get("username"):
        auth = f"{quote(str(p['username']), safe='')}:{quote(str(p.get('password', '')), safe='')}@"
    scheme = "https" if p.get("tls") else "http"
    return f"{scheme}://{auth}{p['server']}:{p['port']}"


def test(p, timeout=25):
    # -x 指定 UR 代理，覆盖沙箱环境变量里的出口代理
    r = curl(["-x", proxy_url(p), TEST_URL], timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"curl rc={r.returncode}")
    return json.loads(r.stdout)


def main():
    proxies = fetch_proxies()
    print(f"订阅节点 {len(proxies)} 个，逐个测出口…")
    for p in proxies:
        name = p.get("name", "?")
        try:
            info = test(p)
        except Exception as e:
            print(f"  {name}: 不通（{e}）")
            continue
        if info.get("status") == "success" and info.get("countryCode") == "US":
            print(f"  {name}: 通，出口 {info.get('query')} {info.get('isp')} hosting={info.get('hosting')}")
            with open(OUT, "w") as f:
                f.write(f"PROXY_SERVER=socks5://127.0.0.1:10081\nUR_NODE_NAME='{name}'\n")
            os.chmod(OUT, 0o600)
            # Chrome 对带认证的 https 代理支持差，经 sing-box 转本地 SOCKS
            cfg = {
                "log": {"level": "warn"},
                "inbounds": [{"type": "socks", "tag": "in", "listen": "127.0.0.1", "listen_port": 10081}],
                "outbounds": [{
                    "type": "http", "tag": "ur", "server": p["server"], "server_port": int(p["port"]),
                    "username": str(p.get("username", "")), "password": str(p.get("password", "")),
                    "tls": {"enabled": bool(p.get("tls")), "server_name": p["server"]},
                }],
            }
            cfg_path = os.path.join(os.path.dirname(OUT), "singbox.json")
            with open(cfg_path, "w") as f:
                json.dump(cfg, f)
            os.chmod(cfg_path, 0o600)
            print(f"已选 {name}，写入 .proxy_env")
            return 0
        print(f"  {name}: 出口非美国 {info.get('countryCode')} {info.get('query')}")
    print("10 个节点全不可用")
    return 1


if __name__ == "__main__":
    sys.exit(main())
