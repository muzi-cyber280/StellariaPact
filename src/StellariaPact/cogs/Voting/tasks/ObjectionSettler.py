import asyncio
import logging
import random

from discord.ext import commands, tasks

from StellariaPact.cogs.Voting.VotingLogic import VotingLogic
from StellariaPact.share import StellariaPactBot

logger = logging.getLogger(__name__)


class ObjectionSettler(commands.Cog):
    """每分钟结算满 12 小时的异议选项。"""

    def __init__(self, bot: StellariaPactBot):
        self.bot = bot
        self.logic = VotingLogic(bot)
        self.settle_expired_objections.start()

    def cog_unload(self):
        self.settle_expired_objections.cancel()

    @tasks.loop(minutes=1)
    async def settle_expired_objections(self):
        """单次扫描失败只记录，不中断后续循环。"""
        try:
            settlements = await self.logic.settle_expired_objections()
        except Exception:
            logger.exception("结算过期异议失败")
            return
        for settlement in settlements:
            self.bot.dispatch("objection_vote_settled", settlement)

    @settle_expired_objections.before_loop
    async def before_settle_expired_objections(self):
        await self.bot.wait_until_ready()
        # 错开多个定时任务的启动时间，避免同一秒集中扫库
        await asyncio.sleep(random.randint(0, 30))
