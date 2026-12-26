"""Work that goes on after the answer, as Vercel does it."""

import asyncio

from vercel.cache.context import set_context

from src.utils.afterwards import afterwards


def run(work):
    return asyncio.run(work)


def test_on_vercel_nobody_waits():
    async def check():
        given, done = [], []

        async def work():
            done.append(1)

        set_context(wait_until=given.append)
        await afterwards(work())
        assert (len(given), done) == (1, [])
        await given[0]
        assert done == [1]

    run(check())


def test_elsewhere_it_ends_before_the_answer():
    async def check():
        done = []

        async def work():
            done.append(1)

        set_context(wait_until=None)
        await afterwards(work())
        assert done == [1]

    run(check())


def test_an_error_is_only_logged():
    async def fail():
        raise ValueError("no")

    run(afterwards(fail()))
