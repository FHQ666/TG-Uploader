import os
import asyncio
import ssl
import time
import ipaddress

def endpoint():
    address=os.getenv("TG_SOCKS_HOST","")
    if not address:
        return None
    return ("socks5",str(ipaddress.IPv4Address(address)),int(os.environ["TG_SOCKS_PORT"]),True)

def client_proxy(enabled):
    if not enabled:
        return None
    address=endpoint()
    if not address:
        raise ValueError("当前镜像未配置代理，请检查部署设置")
    return address

async def probe(check_ip=False):
    from python_socks.async_.asyncio import Proxy
    from python_socks import ProxyType
    _,host,port,_=client_proxy(True)
    remote="api.ipify.org" if check_ip else "api.telegram.org"
    start=time.monotonic()
    async with asyncio.timeout(15):
        sock=await Proxy.create(ProxyType.SOCKS5,host,port,rdns=True).connect(dest_host=remote,dest_port=443,timeout=10)
        try:
            reader,writer=await asyncio.open_connection(sock=sock,ssl=ssl.create_default_context(),server_hostname=remote)
            try:
                ms=round((time.monotonic()-start)*1000)
                result={"ms":ms}
                if check_ip:
                    writer.write(b"GET / HTTP/1.0\r\nHost: api.ipify.org\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    headers=await reader.readuntil(b"\r\n\r\n")
                    if headers.split()[1]!=b"200":
                        raise OSError()
                    result["ip"]=str(ipaddress.ip_address((await reader.readline())[:64].decode().strip()))
                return result
            finally:
                writer.close()
        finally:
            sock.close()
