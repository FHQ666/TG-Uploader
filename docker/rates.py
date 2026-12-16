import asyncio
import time


class Throttle:
    def __init__(self):
        self.next=0
        self.rate=0

    async def wait(self,n):
        if not self.rate:
            return
        now=time.monotonic()
        start=max(now,self.next)
        self.next=start+n/(self.rate*1048576)
        await asyncio.sleep(start-now)


up=Throttle()
down=Throttle()
