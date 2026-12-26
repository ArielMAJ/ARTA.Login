"""
Work that nobody waits for, such as an email to the owner. On Vercel the person gets the
answer, and the function goes on only until this work ends. It isn't tried again.
"""

from collections.abc import Coroutine

from loguru import logger
from vercel.cache.context import get_context
from vercel.functions import wait_until


async def _safely(work: Coroutine) -> None:
    try:
        await work
    except Exception as error:  # Nothing here is worth an error for the person
        logger.error(f"Work after the answer failed: {type(error).__name__}")


async def afterwards(work: Coroutine) -> None:
    if get_context().wait_until:
        wait_until(_safely(work))
    else:
        # Outside of Vercel, where nothing would keep it going
        await _safely(work)
