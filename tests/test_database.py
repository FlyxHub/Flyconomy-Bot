"""Tests for the persistence layer."""

from __future__ import annotations

import asyncio
import contextlib
import random

import pytest

from flyconomy import economy
from flyconomy.database import Database
from flyconomy.errors import DailyBuyLimitError, InsufficientFundsError
from tests.conftest import ALICE, BOB, CAROL

#: Any calendar day. The buying ledger is keyed by day, so tests that are not
#: about the limit pass one fixed day and a limit far above what they spend.
DAY = "2026-01-01"


class TestAccounts:
    async def test_a_new_member_starts_with_the_documented_balances(self, db: Database):
        account = await db.get_account(ALICE)
        assert account.wallet == economy.STARTING_WALLET
        assert account.bank == economy.STARTING_BANK
        assert account.crypto == 0
        assert account.miner == 0

    async def test_find_account_does_not_create_one(self, db: Database):
        assert await db.find_account(ALICE) is None

    async def test_get_account_is_idempotent(self, db: Database):
        first = await db.get_account(ALICE)
        await db.add_wallet(ALICE, 500)
        second = await db.get_account(ALICE)
        assert second.wallet == first.wallet + 500

    async def test_ensure_account_never_overwrites_a_balance(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        await db.ensure_account(ALICE)
        account = await db.get_account(ALICE)
        assert account.bank == economy.STARTING_BANK + 10_000

    async def test_net_worth_includes_flyxcoin(self, db: Database):
        await db.add_crypto(ALICE, 3)
        account = await db.get_account(ALICE)
        assert account.net_worth == economy.STARTING_BANK + 3 * economy.FLX_PRICE

    async def test_delete_account_removes_the_row(self, db: Database):
        await db.get_account(ALICE)
        assert await db.delete_account(ALICE) is True
        assert await db.find_account(ALICE) is None

    async def test_deleting_a_missing_account_reports_nothing_removed(self, db: Database):
        assert await db.delete_account(ALICE) is False

    async def test_purge_removes_the_account_and_the_lottery_entry(self, db: Database):
        await db.add_bank(ALICE, 5_000)
        await db.enter_lottery(ALICE, 1_000)

        result = await db.purge_user(ALICE)

        assert result.account is True
        assert result.lottery_entries == 1
        assert result.found is True
        assert await db.find_account(ALICE) is None
        assert await db.lottery_entrants() == []

    async def test_purge_reports_an_id_that_was_never_in_the_database(self, db: Database):
        result = await db.purge_user(ALICE)

        assert result.account is False
        assert result.lottery_entries == 0
        assert result.found is False

    async def test_purge_removes_an_entry_left_without_an_account(self, db: Database):
        await db.add_bank(ALICE, 5_000)
        await db.enter_lottery(ALICE, 1_000)
        # A ticket with no account behind it, which is how a member deleted
        # before purge_user existed would look.
        await db._db.execute("DELETE FROM bank WHERE user = ?", (ALICE,))

        result = await db.purge_user(ALICE)

        assert result.account is False
        assert result.lottery_entries == 1
        assert result.found is True

    async def test_purge_leaves_other_members_alone(self, db: Database):
        await db.add_bank(BOB, 5_000)
        await db.enter_lottery(BOB, 1_000)

        await db.purge_user(ALICE)

        assert await db.find_account(BOB) is not None
        assert await db.lottery_entrants() == [BOB]

    async def test_purge_accepts_an_id_no_real_member_could_own(self, db: Database):
        await db.add_wallet(1, 5)

        assert (await db.purge_user(1)).account is True
        assert await db.find_account(1) is None

    async def test_resetting_a_member_also_clears_their_lottery_entry(self, db: Database):
        await db.add_bank(ALICE, 5_000)
        await db.enter_lottery(ALICE, 1_000)

        assert await db.delete_account(ALICE) is True
        assert await db.lottery_entrants() == []


class TestBalanceChanges:
    async def test_credit_and_debit(self, db: Database):
        await db.add_wallet(ALICE, 250)
        await db.add_wallet(ALICE, -100)
        assert (await db.get_account(ALICE)).wallet == 150

    async def test_a_debit_below_zero_is_refused(self, db: Database):
        with pytest.raises(InsufficientFundsError):
            await db.add_wallet(ALICE, -1)

    async def test_a_refused_debit_leaves_the_balance_untouched(self, db: Database):
        await db.add_wallet(ALICE, 100)
        with pytest.raises(InsufficientFundsError):
            await db.add_wallet(ALICE, -101)
        assert (await db.get_account(ALICE)).wallet == 100

    async def test_the_error_reports_the_shortfall(self, db: Database):
        await db.add_wallet(ALICE, 40)
        with pytest.raises(InsufficientFundsError) as caught:
            await db.add_wallet(ALICE, -100)
        assert caught.value.available == 40
        assert caught.value.requested == 100

    async def test_crypto_cannot_go_negative(self, db: Database):
        with pytest.raises(InsufficientFundsError) as caught:
            await db.add_crypto(ALICE, -1)
        assert caught.value.currency == "Flyxcoin"

    async def test_an_unknown_column_is_rejected(self, db: Database):
        with pytest.raises(ValueError, match="unsupported balance column"):
            await db._adjust(ALICE, column="miner", amount=1, currency="levels")

    async def test_concurrent_credits_do_not_lose_updates(self, db: Database):
        # The original bot read a balance into Python and wrote it back, so
        # interleaved commands overwrote each other. These run as relative SQL
        # updates, so every one of them lands.
        await asyncio.gather(*(db.add_wallet(ALICE, 10) for _ in range(50)))
        assert (await db.get_account(ALICE)).wallet == 500

    async def test_concurrent_debits_cannot_overdraw(self, db: Database):
        await db.add_wallet(ALICE, 100)
        results = await asyncio.gather(
            *(db.add_wallet(ALICE, -30) for _ in range(10)),
            return_exceptions=True,
        )
        succeeded = sum(1 for result in results if result is None)
        assert succeeded == 3
        assert (await db.get_account(ALICE)).wallet == 10


class TestTransfers:
    async def test_deposit_moves_cash_from_wallet_to_bank(self, db: Database):
        await db.add_wallet(ALICE, 500)
        await db.transfer(ALICE, source="wallet", destination="bank", amount=200)
        account = await db.get_account(ALICE)
        assert account.wallet == 300
        assert account.bank == economy.STARTING_BANK + 200

    async def test_withdraw_moves_cash_from_bank_to_wallet(self, db: Database):
        await db.transfer(ALICE, source="bank", destination="wallet", amount=1_000)
        account = await db.get_account(ALICE)
        assert account.wallet == 1_000
        assert account.bank == 0

    async def test_a_transfer_preserves_total_cash(self, db: Database):
        await db.add_wallet(ALICE, 777)
        before = await db.get_account(ALICE)
        await db.transfer(ALICE, source="wallet", destination="bank", amount=500)
        after = await db.get_account(ALICE)
        assert before.wallet + before.bank == after.wallet + after.bank

    async def test_an_oversized_transfer_is_refused_atomically(self, db: Database):
        before = await db.get_account(ALICE)
        with pytest.raises(InsufficientFundsError):
            await db.transfer(ALICE, source="wallet", destination="bank", amount=1)
        assert await db.get_account(ALICE) == before

    async def test_a_negative_transfer_is_rejected(self, db: Database):
        with pytest.raises(ValueError, match="must not be negative"):
            await db.transfer(ALICE, source="wallet", destination="bank", amount=-5)

    async def test_a_non_cash_column_is_rejected(self, db: Database):
        with pytest.raises(ValueError, match="unsupported cash columns"):
            await db.transfer(ALICE, source="crypto", destination="bank", amount=1)


class TestCryptoMarket:
    async def test_buying_charges_the_bank_and_credits_coins(self, db: Database):
        await db.add_bank(ALICE, 30_000)
        cost = await db.buy_crypto(ALICE, 3, DAY, 100)
        account = await db.get_account(ALICE)
        assert cost == 3 * economy.FLX_PRICE
        assert account.crypto == 3
        assert account.bank == economy.STARTING_BANK

    async def test_buying_more_than_you_can_afford_is_refused(self, db: Database):
        with pytest.raises(InsufficientFundsError):
            await db.buy_crypto(ALICE, 1, DAY, 100)
        assert (await db.get_account(ALICE)).crypto == 0

    async def test_selling_credits_the_bank(self, db: Database):
        await db.add_crypto(ALICE, 2)
        proceeds = await db.sell_crypto(ALICE, 2)
        account = await db.get_account(ALICE)
        assert proceeds == 2 * economy.FLX_PRICE
        assert account.crypto == 0
        assert account.bank == economy.STARTING_BANK + proceeds

    async def test_selling_coins_you_lack_is_refused(self, db: Database):
        await db.add_crypto(ALICE, 1)
        with pytest.raises(InsufficientFundsError) as caught:
            await db.sell_crypto(ALICE, 2)
        assert caught.value.currency == "Flyxcoin"
        assert (await db.get_account(ALICE)).crypto == 1

    async def test_buying_then_selling_returns_the_original_bank_balance(self, db: Database):
        await db.add_bank(ALICE, 50_000)
        before = (await db.get_account(ALICE)).bank
        await db.buy_crypto(ALICE, 5, DAY, 100)
        await db.sell_crypto(ALICE, 5)
        assert (await db.get_account(ALICE)).bank == before

    @pytest.mark.parametrize("amount", [0, -1])
    async def test_non_positive_trades_are_rejected(self, db: Database, amount):
        with pytest.raises(ValueError, match="must be positive"):
            await db.buy_crypto(ALICE, amount, DAY, 100)
        with pytest.raises(ValueError, match="must be positive"):
            await db.sell_crypto(ALICE, amount)

    async def test_total_crypto_sums_every_holder(self, db: Database):
        await db.add_crypto(ALICE, 4)
        await db.add_crypto(BOB, 6)
        await db.get_account(CAROL)
        assert await db.total_crypto() == 10

    async def test_total_crypto_is_zero_on_an_empty_database(self, db: Database):
        assert await db.total_crypto() == 0


class TestDailyBuyLimit:
    async def test_buying_up_to_the_limit_is_allowed(self, db: Database):
        await db.add_bank(ALICE, 100 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        assert (await db.get_account(ALICE)).crypto == 100

    async def test_buying_past_the_limit_is_refused(self, db: Database):
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        with pytest.raises(DailyBuyLimitError) as caught:
            await db.buy_crypto(ALICE, 101, DAY, 100)
        assert caught.value.remaining == 100
        assert caught.value.limit == 100

    async def test_the_limit_accumulates_across_purchases(self, db: Database):
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 60, DAY, 100)
        await db.buy_crypto(ALICE, 40, DAY, 100)
        with pytest.raises(DailyBuyLimitError) as caught:
            await db.buy_crypto(ALICE, 1, DAY, 100)
        assert caught.value.remaining == 0

    async def test_a_refused_purchase_costs_nothing(self, db: Database):
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        before = (await db.get_account(ALICE)).bank
        with pytest.raises(DailyBuyLimitError):
            await db.buy_crypto(ALICE, 101, DAY, 100)
        account = await db.get_account(ALICE)
        assert account.bank == before
        assert account.crypto == 0
        assert await db.coins_bought_today(DAY, ALICE) == 0

    async def test_the_limit_is_per_member(self, db: Database):
        await db.add_bank(ALICE, 100 * economy.FLX_PRICE)
        await db.add_bank(BOB, 100 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        await db.buy_crypto(BOB, 100, DAY, 100)
        assert (await db.get_account(BOB)).crypto == 100

    async def test_the_limit_resets_on_the_next_day(self, db: Database):
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        await db.buy_crypto(ALICE, 100, "2026-01-02", 100)
        assert (await db.get_account(ALICE)).crypto == 200

    async def test_selling_is_not_capped(self, db: Database):
        # Only buying is bounded: a member can sell only what they already
        # bought or mined, so a cap there would strand coins.
        await db.add_crypto(ALICE, 5_000)
        await db.sell_crypto(ALICE, 5_000)
        assert (await db.get_account(ALICE)).crypto == 0

    async def test_selling_does_not_refund_the_day_s_allowance(self, db: Database):
        # Otherwise a member could churn buy/sell all day and never hit the cap,
        # which is the exact loop the cap exists to bound.
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        await db.sell_crypto(ALICE, 100)
        with pytest.raises(DailyBuyLimitError):
            await db.buy_crypto(ALICE, 1, DAY, 100)

    async def test_a_self_reset_does_not_clear_the_day_s_purchases(self, db: Database):
        # The same reasoning as the `resets` row: a limit a member can clear
        # themselves is not a limit.
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        await db.reset_account(ALICE, now=0.0)
        assert await db.coins_bought_today(DAY, ALICE) == 100

    async def test_a_staff_purge_does_clear_it(self, db: Database):
        await db.add_bank(ALICE, 200 * economy.FLX_PRICE)
        await db.buy_crypto(ALICE, 100, DAY, 100)
        await db.purge_user(ALICE)
        assert await db.coins_bought_today(DAY, ALICE) == 0


class TestMarketState:
    async def test_a_new_database_starts_calm_at_the_base_price(self, db: Database):
        state = await db.get_market()
        assert state == economy.MarketState(price=economy.FLX_PRICE)

    async def test_the_regime_round_trips(self, db: Database):
        stored = economy.MarketState(price=14_000, regime="bull", ticks_left=7)
        await db.set_market(stored)
        assert await db.get_market() == stored

    async def test_a_non_positive_price_is_rejected(self, db: Database):
        with pytest.raises(ValueError, match="must be positive"):
            await db.set_market(economy.MarketState(price=0))

    async def test_the_price_and_the_regime_move_together(self, db: Database):
        await db.set_market(economy.MarketState(price=16_000, regime="bear", ticks_left=3))
        await db.set_market(economy.MarketState(price=9_000))
        state = await db.get_market()
        assert (state.price, state.regime, state.ticks_left) == (9_000, "calm", 0)


class TestLiveFlxPrice:
    async def test_a_new_database_starts_at_the_base_price(self, db: Database):
        assert await db.get_flx_price() == economy.FLX_PRICE

    async def test_buying_charges_the_live_price(self, db: Database):
        await db.set_market(economy.MarketState(price=5_000))
        await db.add_bank(ALICE, 15_000)
        cost = await db.buy_crypto(ALICE, 3, DAY, 100)
        assert cost == 15_000
        assert (await db.get_account(ALICE)).crypto == 3

    async def test_selling_credits_the_live_price(self, db: Database):
        await db.set_market(economy.MarketState(price=20_000))
        await db.add_crypto(ALICE, 2)
        proceeds = await db.sell_crypto(ALICE, 2)
        assert proceeds == 40_000

    async def test_get_account_reports_the_price_it_was_read_at(self, db: Database):
        await db.set_market(economy.MarketState(price=6_000))
        assert (await db.get_account(ALICE)).flx_price == 6_000

    async def test_net_worth_reflects_the_live_price(self, db: Database):
        await db.add_crypto(ALICE, 2)
        await db.set_market(economy.MarketState(price=6_000))
        account = await db.get_account(ALICE)
        assert account.net_worth == economy.STARTING_BANK + 12_000


class TestFlxProfit:
    async def test_profit_is_measured_against_average_cost(self, db: Database):
        await db.add_bank(ALICE, 100_000)
        await db.set_market(economy.MarketState(price=8_000))
        await db.buy_crypto(ALICE, 2, DAY, 100)
        await db.set_market(economy.MarketState(price=11_000))
        await db.buy_crypto(ALICE, 1, DAY, 100)
        account = await db.get_account(ALICE)
        assert (account.flx_basis, account.flx_unrealized) == (27_000, 6_000)

        await db.sell_crypto(ALICE, 1)

        account = await db.get_account(ALICE)
        assert (account.flx_basis, account.flx_realized) == (18_000, 2_000)
        assert account.flx_unrealized == 4_000

    async def test_mined_coins_cost_nothing(self, db: Database):
        await db.add_crypto(ALICE, 2)
        await db.sell_crypto(ALICE, 1)
        account = await db.get_account(ALICE)
        assert account.flx_basis == 0
        assert account.flx_realized == account.flx_unrealized == economy.FLX_PRICE

    async def test_sent_coins_take_their_cost_along(self, db: Database):
        await db.add_bank(ALICE, 30_000)
        await db.buy_crypto(ALICE, 3, DAY, 100)
        await db.transfer_crypto(ALICE, BOB, 1)
        sender, recipient = await db.get_account(ALICE), await db.get_account(BOB)
        assert (sender.flx_basis, recipient.flx_basis) == (20_000, 10_000)
        assert sender.flx_realized == recipient.flx_realized == 0

    async def test_a_refused_trade_records_nothing(self, db: Database):
        await db.add_crypto(ALICE, 1)
        for refused in (db.buy_crypto(ALICE, 50, DAY, 100), db.sell_crypto(ALICE, 2)):
            with pytest.raises(InsufficientFundsError):
                await refused
        account = await db.get_account(ALICE)
        assert (account.flx_basis, account.flx_realized) == (0, 0)

    async def test_a_reset_starts_the_record_over(self, db: Database):
        await db.add_bank(ALICE, 20_000)
        await db.buy_crypto(ALICE, 2, DAY, 100)
        await db.sell_crypto(ALICE, 1)
        await db.reset_account(ALICE, 0.0)
        account = await db.get_account(ALICE)
        assert (account.flx_basis, account.flx_realized) == (0, 0)

    async def test_the_books_balance_to_the_dollar(self, db: Database):
        """Profit is cash out less cash in, whatever happened in between."""
        rng = random.Random(7)
        for user in (ALICE, BOB):
            await db.add_bank(user, 10_000_000)
        before = [(await db.get_account(u)).bank for u in (ALICE, BOB)]
        for _ in range(300):
            user, other = rng.sample((ALICE, BOB), 2)
            await db.set_market(economy.MarketState(price=rng.randint(5_000, 20_000)))
            held = (await db.get_account(user)).crypto
            move = rng.choice(("buy", "mine", "sell", "send"))
            if move == "buy":
                await db.buy_crypto(user, rng.randint(1, 7), DAY, 10_000)
            elif move == "mine":
                await db.add_crypto(user, 1)
            elif held and move == "sell":
                await db.sell_crypto(user, rng.randint(1, held))
            elif held and move == "send":
                await db.transfer_crypto(user, other, rng.randint(1, held))

        accounts = [await db.get_account(u) for u in (ALICE, BOB)]
        cash = sum(a.bank for a in accounts) - sum(before)
        assert sum(a.flx_realized - a.flx_basis for a in accounts) == cash
        for account in accounts:
            if account.crypto:
                await db.add_crypto(account.user_id, -account.crypto)
            assert (await db.get_account(account.user_id)).flx_basis == 0


class TestPeerTransfers:
    async def test_sending_coins_moves_them(self, db: Database):
        await db.add_crypto(ALICE, 5)
        await db.transfer_crypto(ALICE, BOB, 2)
        assert (await db.get_account(ALICE)).crypto == 3
        assert (await db.get_account(BOB)).crypto == 2

    async def test_sending_coins_preserves_the_total_supply(self, db: Database):
        await db.add_crypto(ALICE, 5)
        await db.transfer_crypto(ALICE, BOB, 5)
        assert await db.total_crypto() == 5

    async def test_sending_more_than_you_hold_moves_nothing(self, db: Database):
        await db.add_crypto(ALICE, 1)
        with pytest.raises(InsufficientFundsError):
            await db.transfer_crypto(ALICE, BOB, 2)
        assert (await db.get_account(ALICE)).crypto == 1
        assert await db.find_account(BOB) is None or (await db.get_account(BOB)).crypto == 0

    async def test_stealing_moves_wallet_cash(self, db: Database):
        await db.add_wallet(BOB, 400)
        await db.steal(ALICE, BOB, 150)
        assert (await db.get_account(ALICE)).wallet == 150
        assert (await db.get_account(BOB)).wallet == 250

    async def test_stealing_more_than_the_victim_has_is_refused(self, db: Database):
        await db.add_wallet(BOB, 10)
        with pytest.raises(InsufficientFundsError):
            await db.steal(ALICE, BOB, 11)
        assert (await db.get_account(BOB)).wallet == 10
        assert (await db.get_account(ALICE)).wallet == 0

    @pytest.mark.parametrize("amount", [0, -5])
    async def test_non_positive_amounts_are_rejected(self, db: Database, amount):
        with pytest.raises(ValueError, match="must be positive"):
            await db.steal(ALICE, BOB, amount)
        with pytest.raises(ValueError, match="must be positive"):
            await db.transfer_crypto(ALICE, BOB, amount)


class TestBounties:
    async def test_posting_debits_the_bank_and_keeps_the_fee_back(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        before = (await db.get_account(ALICE)).bank

        total = await db.post_bounty(ALICE, BOB, 1_000)

        assert total == 1_000 - economy.bounty_fee(1_000)
        assert (await db.get_account(ALICE)).bank == before - 1_000

    async def test_bounties_from_several_posters_stack(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        await db.add_bank(CAROL, 1_000)
        await db.post_bounty(ALICE, BOB, 1_000)
        await db.post_bounty(CAROL, BOB, 500)
        await db.post_bounty(ALICE, BOB, 500)

        [entry] = await db.top_bounties()
        assert entry.user_id == BOB
        assert entry.amount == 2_000 - 2 * economy.bounty_fee(500) - economy.bounty_fee(1_000)

    async def test_a_bounty_the_bank_cannot_cover_moves_nothing(self, db: Database):
        await db.ensure_account(ALICE)
        bank = (await db.get_account(ALICE)).bank
        with pytest.raises(InsufficientFundsError):
            await db.post_bounty(ALICE, BOB, bank + 1)
        assert await db.top_bounties() == []

    async def test_a_robbery_collects_every_bounty_on_the_victim(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        await db.post_bounty(ALICE, BOB, 1_000)
        await db.add_wallet(BOB, 400)
        await db.ensure_account(CAROL)
        carol_before = (await db.get_account(CAROL)).wallet

        collected = await db.steal(CAROL, BOB, 100)

        assert collected == 900
        assert (await db.get_account(CAROL)).wallet == carol_before + 100 + 900
        assert await db.top_bounties() == []

    async def test_a_refused_robbery_collects_nothing(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        await db.post_bounty(ALICE, BOB, 1_000)
        await db.add_wallet(BOB, 10)

        with pytest.raises(InsufficientFundsError):
            await db.steal(CAROL, BOB, 11)

        assert (await db.top_bounties())[0].amount == 900

    async def test_a_self_reset_does_not_clear_a_bounty(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        await db.post_bounty(ALICE, BOB, 1_000)
        await db.ensure_account(BOB)

        await db.reset_account(BOB, now=0.0)

        assert (await db.top_bounties())[0].amount == 900

    async def test_purging_the_target_refunds_the_posters(self, db: Database):
        await db.add_bank(ALICE, 1_000)
        before = (await db.get_account(ALICE)).bank
        await db.post_bounty(ALICE, BOB, 1_000)

        await db.purge_user(BOB)

        assert (await db.get_account(ALICE)).bank == before - economy.bounty_fee(1_000)
        assert await db.top_bounties() == []


class TestTaxedTransfers:
    async def test_the_recipient_is_credited_net_of_the_tax(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        split = economy.split_transfer(1_000)
        await db.pay(ALICE, BOB, split, creator_id=CAROL)
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 9_000
        assert (await db.get_account(BOB)).bank == economy.STARTING_BANK + 950

    async def test_the_pot_and_the_creator_split_the_tax(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        before = (await db.lottery_state()).pot
        split = economy.split_transfer(1_000)
        await db.pay(ALICE, BOB, split, creator_id=CAROL)
        assert (await db.lottery_state()).pot == before + 25
        assert (await db.get_account(CAROL)).bank == economy.STARTING_BANK + 25

    async def test_an_unconfigured_creator_destroys_that_half(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        split = economy.split_transfer(1_000)
        await db.pay(ALICE, BOB, split, creator_id=None)
        # The pot still takes its half; the creator's simply stops existing.
        assert (await db.lottery_state()).pot == 25
        moved = (await db.get_account(BOB)).bank - economy.STARTING_BANK
        assert moved == 950

    async def test_paying_more_than_the_bank_holds_moves_nothing(self, db: Database):
        split = economy.split_transfer(economy.STARTING_BANK + 1_000)
        with pytest.raises(InsufficientFundsError):
            await db.pay(ALICE, BOB, split, creator_id=CAROL)
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK
        assert await db.find_account(BOB) is None
        assert (await db.lottery_state()).pot == 0

    async def test_a_refused_transfer_does_not_pay_the_creator(self, db: Database):
        # The tax must not be collectable on a transfer that never happened.
        await db.add_bank(CAROL, 0)
        split = economy.split_transfer(economy.STARTING_BANK + 1_000)
        with pytest.raises(InsufficientFundsError):
            await db.pay(ALICE, BOB, split, creator_id=CAROL)
        assert (await db.get_account(CAROL)).bank == economy.STARTING_BANK

    async def test_a_creator_who_sends_still_ends_poorer(self, db: Database):
        # Getting half the tax back is not a refund: the pot's half is gone.
        await db.add_bank(ALICE, 10_000)
        before = (await db.get_account(ALICE)).bank
        split = economy.split_transfer(1_000)
        await db.pay(ALICE, BOB, split, creator_id=ALICE)
        assert (await db.get_account(ALICE)).bank == before - 1_000 + 25

    async def test_concurrent_transfers_cannot_overdraw_the_sender(self, db: Database):
        await db.add_bank(ALICE, 2_000)  # 3_000 total: exactly three transfers
        split = economy.split_transfer(1_000)
        results = await asyncio.gather(
            *(db.pay(ALICE, BOB, split, creator_id=CAROL) for _ in range(10)),
            return_exceptions=True,
        )
        assert sum(1 for result in results if result is None) == 3
        assert (await db.get_account(ALICE)).bank == 0
        assert (await db.get_account(BOB)).bank == economy.STARTING_BANK + 3 * 950


class TestAccountCreation:
    async def test_a_refused_write_elsewhere_does_not_undo_a_new_account(self, db: Database):
        # A refused bet rolls its transaction back; a new member's account
        # created alongside it must not be rolled back with it.
        await db.get_account(ALICE)
        refused, created = await asyncio.gather(
            db.add_wallet(ALICE, -1_000_000), db.get_account(BOB), return_exceptions=True
        )

        assert isinstance(refused, InsufficientFundsError)
        assert not isinstance(created, BaseException)
        assert created.bank == economy.STARTING_BANK


class TestTransactions:
    async def test_a_write_cancelled_mid_begin_does_not_wedge_the_next_one(self, db: Database):
        # Shutdown cancels loops that may be mid-write; the BEGIN still runs on
        # aiosqlite's thread and must not be left open.
        write = asyncio.create_task(db.add_wallet(ALICE, 5))
        await asyncio.sleep(0)
        write.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await write

        await db.add_wallet(ALICE, 5)
        assert (await db.get_account(ALICE)).wallet >= 5


class TestMinerUpgrades:
    async def test_upgrading_charges_the_bank_and_raises_the_level(self, db: Database):
        assert await db.buy_miner_upgrade(ALICE) == (1, economy.UPGRADE_COST[0])
        account = await db.get_account(ALICE)
        assert account.miner == 1
        assert account.bank == economy.STARTING_BANK - economy.UPGRADE_COST[0]

    async def test_an_unaffordable_upgrade_changes_nothing(self, db: Database):
        await db.buy_miner_upgrade(ALICE)
        with pytest.raises(InsufficientFundsError):
            await db.buy_miner_upgrade(ALICE)
        account = await db.get_account(ALICE)
        assert account.miner == 1
        assert account.bank == economy.STARTING_BANK - economy.UPGRADE_COST[0]

    async def test_racing_upgrades_each_pay_their_own_level(self, db: Database):
        await db.add_bank(ALICE, sum(economy.UPGRADE_COST.values()))

        bought = await asyncio.gather(*(db.buy_miner_upgrade(ALICE) for _ in range(7)))

        assert sorted(b for b in bought if b) == [
            (level + 1, cost) for level, cost in sorted(economy.UPGRADE_COST.items())
        ]
        assert bought.count(None) == 2
        assert (await db.get_account(ALICE)).miner == economy.MAX_MINER_LEVEL

    async def test_set_miner_level_overrides_the_level(self, db: Database):
        await db.set_miner_level(ALICE, economy.ADMIN_MINER_LEVEL)
        assert (await db.get_account(ALICE)).miner == economy.ADMIN_MINER_LEVEL


class TestSecurityUpgrades:
    async def test_a_new_account_is_undefended(self, db: Database):
        assert (await db.get_account(ALICE)).security == 0

    async def test_upgrading_charges_the_bank_and_raises_the_level(self, db: Database):
        await db.add_bank(ALICE, 10_000)

        bought = await db.buy_security_upgrade(ALICE)

        assert bought == (1, economy.SECURITY_COST[0])
        account = await db.get_account(ALICE)
        assert account.security == 1
        assert account.bank == economy.STARTING_BANK + 10_000 - economy.SECURITY_COST[0]

    async def test_each_level_is_priced_from_the_level_actually_held(self, db: Database):
        await db.add_bank(ALICE, sum(economy.SECURITY_COST.values()))

        for level in sorted(economy.SECURITY_COST):
            assert await db.buy_security_upgrade(ALICE) == (level + 1, economy.SECURITY_COST[level])

        assert (await db.get_account(ALICE)).security == economy.MAX_SECURITY_LEVEL

    async def test_an_unaffordable_upgrade_changes_nothing(self, db: Database):
        with pytest.raises(InsufficientFundsError):
            await db.buy_security_upgrade(ALICE)

        account = await db.get_account(ALICE)
        assert account.security == 0
        assert account.bank == economy.STARTING_BANK

    async def test_a_maxed_wallet_is_not_charged(self, db: Database):
        await db.add_bank(ALICE, sum(economy.SECURITY_COST.values()) + 1_000_000)
        for _ in economy.SECURITY_COST:
            await db.buy_security_upgrade(ALICE)
        before = (await db.get_account(ALICE)).bank

        assert await db.buy_security_upgrade(ALICE) is None

        account = await db.get_account(ALICE)
        assert account.security == economy.MAX_SECURITY_LEVEL
        assert account.bank == before

    async def test_a_purge_takes_the_security_level_with_the_account(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        await db.buy_security_upgrade(ALICE)

        await db.purge_user(ALICE)

        # The account is recreated as a brand new player, undefended.
        assert (await db.get_account(ALICE)).security == 0

    async def test_one_members_security_does_not_defend_another(self, db: Database):
        await db.add_bank(ALICE, 10_000)
        await db.buy_security_upgrade(ALICE)

        assert (await db.get_account(BOB)).security == 0


class TestLeaderboards:
    async def test_net_worth_ranking_is_highest_first(self, db: Database):
        await db.add_wallet(ALICE, 100)
        await db.add_wallet(BOB, 5_000)
        await db.add_crypto(CAROL, 1)

        entries = await db.top_net_worth()
        assert [entry.user_id for entry in entries] == [CAROL, BOB, ALICE]

    async def test_net_worth_ranking_counts_coins_at_the_flyxcoin_price(self, db: Database):
        await db.add_crypto(ALICE, 2)
        entries = await db.top_net_worth()
        assert entries[0].amount == economy.STARTING_BANK + 2 * economy.FLX_PRICE

    async def test_net_worth_ranking_uses_the_live_price(self, db: Database):
        await db.add_crypto(ALICE, 2)
        await db.set_market(economy.MarketState(price=6_000))
        entries = await db.top_net_worth()
        assert entries[0].amount == economy.STARTING_BANK + 12_000

    async def test_wallet_ranking_ignores_banked_cash(self, db: Database):
        await db.add_bank(ALICE, 1_000_000)
        await db.add_wallet(BOB, 5)

        entries = await db.top_wallets()
        assert [entry.user_id for entry in entries] == [BOB]

    async def test_rankings_are_capped(self, db: Database):
        for index in range(15):
            await db.add_wallet(ALICE + index, index + 1)
        assert len(await db.top_wallets()) == economy.LEADERBOARD_SIZE

    async def test_a_custom_limit_is_honored(self, db: Database):
        for index in range(5):
            await db.add_wallet(ALICE + index, index + 1)
        assert len(await db.top_wallets(limit=2)) == 2

    async def test_ties_break_consistently(self, db: Database):
        await db.add_wallet(BOB, 100)
        await db.add_wallet(ALICE, 100)
        first = await db.top_wallets()
        second = await db.top_wallets()
        assert [entry.user_id for entry in first] == [entry.user_id for entry in second]

    async def test_coin_ranking_counts_coins_not_money(self, db: Database):
        await db.add_bank(ALICE, 1_000_000)
        await db.add_crypto(BOB, 3)
        await db.add_crypto(CAROL, 7)

        entries = await db.top_crypto()
        assert [(entry.user_id, entry.amount) for entry in entries] == [(CAROL, 7), (BOB, 3)]

    async def test_coin_ranking_is_shorter_than_the_leaderboard(self, db: Database):
        for index in range(10):
            await db.add_crypto(ALICE + index, index + 1)
        assert len(await db.top_crypto()) == economy.FLX_HOLDERS_SHOWN

    async def test_empty_rankings_are_empty_lists(self, db: Database):
        assert await db.top_net_worth() == []
        assert await db.top_wallets() == []
        assert await db.top_crypto() == []


class TestSelfReset:
    """The member-facing reset, which is free to run but pays less each time.

    Everything else a reset touches is deleted, so the one row that decides
    what the next reset is worth has to be the row a reset does not clear.
    """

    async def test_a_reset_wipes_the_balances_and_seeds_the_new_account(self, db):
        await db.add_wallet(ALICE, 9_000)
        await db.add_bank(ALICE, 50_000)
        await db.add_crypto(ALICE, 4)
        await db.buy_miner_upgrade(ALICE)

        outcome = await db.reset_account(ALICE, now=0.0)

        account = await db.get_account(ALICE)
        assert (account.wallet, account.crypto, account.miner) == (0, 0, 0)
        assert account.bank == economy.STARTING_BANK
        assert outcome.seed == economy.STARTING_BANK

    async def test_the_seeded_row_is_written_rather_than_left_to_ensure_account(self, db):
        # If the row were left absent, the member's next command would create
        # it at the full starting bank and quietly undo the whole schedule.
        for _ in range(economy.RESET_SEED_HALVINGS + 1):
            await db.reset_account(ALICE, now=0.0)

        assert (await db.find_account(ALICE)) is not None
        await db.ensure_account(ALICE)
        assert (await db.get_account(ALICE)).bank == 0

    async def test_resets_in_a_row_seed_less_each_time(self, db):
        seeds = [(await db.reset_account(ALICE, now=0.0)).seed for _ in range(5)]
        assert seeds == [1_000, 500, 250, 0, 0]

    async def test_a_reset_is_never_refused(self, db):
        # Losing everything is allowed to be a bad day rather than an error
        # message; the schedule is what makes spamming it pointless.
        for _ in range(20):
            await db.reset_account(ALICE, now=0.0)
        assert await db.find_account(ALICE) is not None

    async def test_a_day_later_the_seed_is_back_to_the_full_stake(self, db):
        for _ in range(economy.RESET_SEED_HALVINGS + 1):
            await db.reset_account(ALICE, now=0.0)

        outcome = await db.reset_account(ALICE, now=economy.RESET_CYCLE_SECONDS)

        assert outcome.seed == economy.STARTING_BANK
        assert outcome.resets == 1

    async def test_a_chain_continues_right_up_to_the_cycle(self, db):
        await db.reset_account(ALICE, now=0.0)

        outcome = await db.reset_account(ALICE, now=economy.RESET_CYCLE_SECONDS - 1)

        assert outcome.seed == economy.STARTING_BANK // 2
        assert outcome.resets == 2

    async def test_the_chain_is_measured_from_the_last_reset_not_the_first(self, db):
        # Each reset re-arms the day, so a member cannot keep a chain alive
        # cheaply and then collect a full stake on the original schedule.
        await db.reset_account(ALICE, now=0.0)
        await db.reset_account(ALICE, now=economy.RESET_CYCLE_SECONDS - 60)

        outcome = await db.reset_account(ALICE, now=economy.RESET_CYCLE_SECONDS)

        assert outcome.seed == economy.STARTING_BANK // 4
        assert outcome.resets == 3

    async def test_the_outcome_says_what_another_reset_would_seed(self, db):
        outcome = await db.reset_account(ALICE, now=0.0)
        assert outcome.next_seed == economy.STARTING_BANK // 2

    async def test_the_history_survives_a_reopen(self, db_path):
        database = await Database.connect(db_path)
        try:
            await database.reset_account(ALICE, now=0.0)
        finally:
            await database.close()

        reopened = await Database.connect(db_path)
        try:
            # A restart must not hand back a full stake; the chain is on disk.
            assert (await reopened.reset_account(ALICE, now=60.0)).seed == 500
        finally:
            await reopened.close()

    async def test_a_reset_leaves_other_members_alone(self, db):
        await db.add_wallet(BOB, 4_000)
        await db.reset_account(BOB, now=0.0)

        await db.reset_account(ALICE, now=0.0)

        assert (await db.get_account(BOB)).bank == economy.STARTING_BANK
        assert (await db.reset_account(BOB, now=0.0)).resets == 2

    async def test_a_reset_refunds_an_opponent_the_way_a_purge_does(self, db):
        await db.add_wallet(ALICE, 5_000)
        await db.add_wallet(BOB, 5_000)
        await db.open_escrow("tictactoe", ALICE, BOB, stake=1_000)

        await db.reset_account(ALICE, now=0.0)

        assert (await db.get_account(BOB)).wallet == 5_000

    async def test_a_moderator_purge_forgives_the_chain(self, db):
        # `$reset` is staff undoing something, not a member working the
        # schedule, so it hands back a clean slate at the full stake.
        await db.reset_account(ALICE, now=0.0)

        await db.purge_user(ALICE)

        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK
        assert (await db.reset_account(ALICE, now=0.0)).resets == 1


class TestLifecycle:
    async def test_the_parent_directory_is_created(self, tmp_path):
        path = tmp_path / "nested" / "deeper" / "bot.db"
        database = await Database.connect(path)
        await database.close()
        assert path.exists()

    async def test_reads_use_a_connection_separate_from_writes(self, db: Database):
        # A read sharing the writer's connection would queue behind whatever
        # that connection's single background thread is doing -- a write, or
        # an occasional WAL checkpoint -- no matter how fast the read itself
        # is. A dedicated connection is what lets it skip that queue.
        assert db._reader is not db._db

    async def test_closing_closes_the_reader_connection_too(self, db_path):
        database = await Database.connect(db_path)
        reader = database._reader
        await database.close()
        with pytest.raises(ValueError):
            await reader.execute("SELECT 1")
