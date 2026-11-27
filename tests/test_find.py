"""What this module promises, held to it by stubs instead of the live portal.

Run from the repo root:  python3 tests/test_find.py

Every test here stands for a fault that actually happened, or for a rule the two feeds
taught us the hard way. The names say which. Nothing here touches the network: the one
door to the feeds (`find._fetch_bounded`) is replaced by a table of answers, so a test
can make the portal slow, refuse a link, answer an empty package, or go quiet for a
week -- the cases a canned example cannot express, because an example serves one answer
per URL and so can never be wrong about the server.
"""
import json
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "node_modules", "@tommos", "module-sdk", "python"))
os.environ.setdefault("TOMMOS_HOSTS",
                      "www.find-tender.service.gov.uk,www.contractsfinder.service.gov.uk")

import find                                                     # noqa: E402
from tommos_module.tools import Answer                           # noqa: E402

NOW = "2026-11-12T00:00:00Z"
TODAY = "2026-11-12"

with open(os.path.join(ROOT, "examples", "a-week-of-uk-tenders", "fts-page.json"),
          encoding="utf-8") as fh:
    _EXAMPLE = json.load(fh)["releases"]
# A real notice from the example: open, on theme, deadline in December.
TENDER = next(r for r in _EXAMPLE if r["ocid"] == "ocds-h6vhtk-06857b")
with open(os.path.join(ROOT, "examples", "a-week-of-uk-tenders", "cf-page.json"),
          encoding="utf-8") as fh:
    HOME_OFFICE = next(r for r in json.load(fh)["releases"]
                       if r["ocid"] == "ocds-b5fd17-bb359a77-8892-420d-bc9d-a65b8b36bb3d")
# A real notice that the sieve must put aside: the work is done, the contract awarded.
AWARDED = next(r for r in _EXAMPLE if r["ocid"] == "ocds-h6vhtk-06ab7a")


def pkg(releases, next_url=None):
    return json.dumps({"releases": releases,
                       "links": ({"next": next_url} if next_url else {})})


class Log:
    """The run's own voice, kept so a test can read what it said."""

    def __init__(self):
        self.warnings, self.reads, self.skips = [], [], []

    def warning(self, text):
        self.warnings.append(text)

    def read(self, where, count):
        self.reads.append((where, count))

    def skipped(self, key, why):
        self.skips.append((key, why))

    def said(self, needle):
        return any(needle in w for w in self.warnings)

    def reported(self, needle):
        return any(needle in where for where, _ in self.reads)


def is_fts(url):
    return url.startswith(find.FTS_API)



def new_act_notice(codes, title, description):
    """A tender shaped as Find a Tender publishes under the Procurement Act 2023."""
    return {
        "ocid": "ocds-h6vhtk-test01", "id": "test01-1", "date": "2026-11-20T10:00:00Z",
        "tag": ["compiled"],
        "tender": {
            "id": "test01", "title": title, "description": description, "status": "active",
            "legalBasis": {"scheme": "UKLEG", "id": "2023/54"},
            "items": [{"id": "1", "additionalClassifications":
                       [{"scheme": "CPV", "id": c} for c in codes]}],
        },
    }

def is_probe(url):
    """The liveness read: a whole week, one release wide (Find a Tender) or no stage (CF)."""
    return ("limit=1&" in url or url.endswith("limit=1")) if is_fts(url) \
        else "stages=" not in url


class Feed:
    """A stubbed portal. `rules` is a list of (match, answer) tried in order.

    `match` is a string that must occur in the URL, or a callable. `answer` is an Answer,
    an Exception to raise, or a callable taking the URL. Anything unmatched gets the
    default: one on-theme notice for a Find a Tender day, nothing for a Contracts Finder
    day, and a live week for either liveness read.
    """

    def __init__(self, *rules):
        self.rules = list(rules)
        self.asked = []

    def __call__(self, url, seconds):
        self.asked.append(url)
        for match, answer in self.rules:
            hit = match(url) if callable(match) else match in url
            if not hit:
                continue
            if callable(answer):
                answer = answer(url)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return Answer(url, 200, self.default(url))

    def default(self, url):
        if is_probe(url):
            return pkg([TENDER])                 # a week is never honestly empty
        return pkg([TENDER] if is_fts(url) else [])

    def fts_days(self):
        return [u for u in self.asked if is_fts(u) and not is_probe(u)]


class ModuleTest(unittest.TestCase):

    def setUp(self):
        self.log = Log()
        self._log, find.log = find.log, self.log
        self._fetch = find._fetch_bounded
        self._knobs = {k: getattr(find, k) for k in
                       ("MIN_PAGE_S", "RUN_BUDGET_S", "MAX_LOOKBACK_DAYS", "LAG_DAYS")}

    def tearDown(self):
        find.log = self._log
        find._fetch_bounded = self._fetch
        for k, v in self._knobs.items():
            setattr(find, k, v)

    def run_module(self, feed, cursor=None, now=NOW):
        find._fetch_bounded = feed
        return find.find({"now": now, "cursor": cursor or {}})

    # ------------------------------------------------------------------ the two feeds

    def test_find_a_tender_is_never_asked_with_a_stage_filter(self):
        """Its `stages` filter returns only old-directive notices: measured 20.11.2026,
        8 of 83 open notices on one day. Contracts Finder's filter of the same name is
        exact and is used."""
        feed = Feed()
        self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"}, "cf2": "2026-11-11"})
        fts = [u for u in feed.asked if is_fts(u)]
        cf = [u for u in feed.asked if not is_fts(u)]
        self.assertTrue(fts, "Find a Tender was not asked at all")
        self.assertFalse([u for u in fts if "stages=" in u], "a stage filter reached Find a Tender")
        self.assertTrue([u for u in cf if "stages=tender" in u])
        self.assertTrue([u for u in cf if "stages=planning" in u])

    def test_a_day_read_in_full_moves_the_mark(self):
        feed = Feed()
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["cursor"]["fts2"]["through"], NOW)
        self.assertIsNone(out["cursor"]["fts2"]["next"])
        self.assertEqual(out["cursor"]["cf2"], TODAY)

    def test_a_day_left_part_way_keeps_the_page_to_carry_on_from(self):
        """The run's time or the portal cuts a four-page day short; the next run must
        resume at that page, not re-read the day."""
        page2 = find.FTS_API + "?page=2"
        feed = Feed((lambda u: is_fts(u) and "page=2" in u, TimeoutError("the page did not arrive within 120 s")),
                    (lambda u: is_fts(u) and not is_probe(u),
                     lambda u: Answer(u, 200, pkg([TENDER], page2))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["cursor"]["fts2"]["next"], page2)
        self.assertEqual(out["cursor"]["fts2"]["through"], "2026-11-11T00:00:00Z")
        self.assertTrue(self.log.said("did not answer this page in time"))

    # ------------------------------------------------- the carried page (v0.1.12)

    def carried_run(self, answer):
        carried = find.FTS_API + "?updatedFrom=2026-11-11T00:00:00Z&carried=yes"
        feed = Feed((lambda u: "carried=yes" in u, answer))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z",
                                              "next": carried},
                                     "cf2": "2026-11-11"})
        return carried, out["cursor"]["fts2"].get("next")

    def test_a_timeout_keeps_the_carried_page(self):
        """v0.1.12. A page that did not arrive is the portal having a bad minute -- the
        commonest thing it does. Dropping the position on that made a slow hour restart a
        four-page day, so the backlog stalled through the very guard meant to prevent it."""
        carried, kept = self.carried_run(TimeoutError("the page did not arrive within 120 s"))
        self.assertEqual(kept, carried)
        self.assertFalse(self.log.said("is dropped"))

    def test_a_refused_link_drops_the_carried_page(self):
        """A 4xx that is not 429 says THIS link is no good. Keeping it would strand the
        day for good, so it goes and the day is read afresh. (The tools return an Answer
        for an ordinary 4xx -- they raise only on 429, 5xx and no answer at all.)"""
        carried, kept = self.carried_run(lambda u: Answer(u, 404, ""))
        self.assertIsNone(kept)
        self.assertTrue(self.log.said("is dropped and this day is read afresh"))

    def test_a_429_keeps_the_carried_page(self):
        """429 is "slow down", not "this link is wrong". We stop and keep our place."""
        carried, kept = self.carried_run(lambda u: Answer(u, 429, ""))
        self.assertEqual(kept, carried)
        self.assertFalse(self.log.said("is dropped"))

    # --------------------------------------------- an empty answer is not a quiet day

    def test_an_empty_day_is_marked_read_when_the_week_before_it_answers(self):
        """Contracts Finder publishes nothing on a Sunday -- a real quiet day exists."""
        feed = Feed((lambda u: is_fts(u) and not is_probe(u), lambda u: Answer(u, 200, pkg([]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["cursor"]["fts2"]["through"], NOW)
        self.assertFalse(self.log.said("nothing at all"))

    def test_an_empty_day_is_not_marked_read_when_the_week_before_it_is_empty_too(self):
        """Measured 20.11.2026: Contracts Finder answered empty for every day of a week,
        and a minute later the same URL for the 19th returned thirteen notices."""
        feed = Feed((lambda u: is_fts(u), lambda u: Answer(u, 200, pkg([]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["cursor"]["fts2"]["through"], "2026-11-11T00:00:00Z")
        self.assertTrue(self.log.said("the feed -- not the day -- is quiet"))

    def test_a_contracts_finder_day_that_answers_nothing_twice_is_left_unread(self):
        feed = Feed((lambda u: not is_fts(u), lambda u: Answer(u, 200, pkg([]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["cursor"].get("cf2"), "2026-11-11")
        self.assertTrue(any("contracts-finder" in w and "is quiet" in w
                            for w in self.log.warnings))

    # ------------------------------------------------- front and backlog (v0.1.10/0.1.11)

    def test_a_mark_far_behind_becomes_a_backlog_behind_the_newest_days(self):
        """A day of this feed takes longer to read than a whole run, so a mark eight days
        back can never be caught up in order: the newest days would go unread for weeks."""
        feed = Feed()
        out = self.run_module(feed, {"fts2": {"through": "2026-11-04T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertTrue(self.log.said("which is a backlog and not a front"))
        self.assertTrue(self.log.reported("the backlog"), "the backlog was not read as its own half")
        front = feed.fts_days()[0]
        self.assertIn("updatedFrom=2026-11-10", front,
                      "the newest days must be read FIRST, before the backlog")
        # This stub answers at once, so the backlog is caught up within the run and closes.
        self.assertTrue(self.log.reported("the backlog is now read in full"))
        self.assertNotIn("lag", out["cursor"]["fts2"])

    def test_a_backlog_too_big_for_one_run_keeps_its_own_place(self):
        """The front and the backlog each keep a mark of their own, so neither holds the
        other up and a run that ends part way loses nothing."""
        feed = Feed((lambda u: is_fts(u) and "updatedFrom=2026-11-05" in u,
                     TimeoutError("the page did not arrive within 120 s")))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-04T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        fts2 = out["cursor"]["fts2"]
        self.assertEqual(fts2["through"], NOW, "the front did not finish")
        lag = fts2.get("lag")
        self.assertIsNotNone(lag, "the backlog lost its place")
        self.assertEqual(lag["through"], "2026-11-05T00:00:00Z")    # one day read, then the fall
        self.assertEqual(lag["until"], "2026-11-10T00:00:00Z")      # now - LAG_DAYS
        self.assertTrue(self.log.reported("still to read: 2026-11-05..2026-11-10"))

    def test_the_front_gets_the_whole_share_when_there_is_no_backlog(self):
        """v0.1.11. The front was held to 60% of Find a Tender's share even with no
        backlog to leave time for, so a run sat idle for 61 s with days still unread."""
        seen = []
        real = find._read_fts_span

        def watched(label, *a, **kw):
            seen.append((label, a[-1]))                            # the deadline is last
            return real(label, *a, **kw)

        find._read_fts_span = watched
        try:
            t0 = time.monotonic()
            self.run_module(Feed(), {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
            whole = find.RUN_BUDGET_S * find.FTS_SHARE
            self.assertEqual(len(seen), 1, "a backlog was read when there is none")
            self.assertAlmostEqual(seen[0][1] - t0, whole, delta=2.0)
        finally:
            find._read_fts_span = real

    def test_the_backlog_says_so_and_leaves_the_cursor_when_it_is_read_in_full(self):
        """The line a watcher waits for: the module cannot be asked whether it is done."""
        feed = Feed()
        out = self.run_module(feed, {"fts2": {
            "through": NOW, "next": None,
            "lag": {"through": "2026-11-09T00:00:00Z", "next": None,
                    "until": "2026-11-10T00:00:00Z"}}, "cf2": "2026-11-11"})
        self.assertTrue(self.log.reported("the backlog is now read in full"))
        self.assertNotIn("lag", out["cursor"]["fts2"])

    def test_the_look_back_cap_says_out_loud_which_days_it_refuses(self):
        """Days older than the cap are lost for good. A module may not lose them quietly."""
        feed = Feed()
        out = self.run_module(feed, {"fts2": {"through": "2026-09-01T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertTrue(self.log.said("never will be"),
                        "days lost to the cap were not named out loud")
        self.assertTrue(self.log.said("reading only from 2026-10-13"))      # now - 30 days
        earliest = sorted(u.split("updatedFrom=")[1][:10] for u in feed.fts_days())[0]
        self.assertGreaterEqual(earliest, "2026-10-13",
                                "the module read behind its own cap")
        self.assertEqual(out["cursor"]["fts2"]["through"], NOW)

    # ----------------------------------------------------------------- cursor and sieve

    def test_the_old_marks_are_dropped_and_their_days_read_again(self):
        """An installation upgrading from a filtered version has a mark standing at days
        it only half read. Those days are re-read once, from FTS_READ_FROM."""
        feed = Feed()
        out = self.run_module(feed, {"fts": "2026-11-16T08:00:00Z", "cf": "2026-11-16"})
        self.assertNotIn("fts", out["cursor"])
        self.assertNotIn("cf", out["cursor"])
        self.assertIn("fts2", out["cursor"])
        asked = feed.fts_days() + [u for u in feed.asked if not is_fts(u)]
        self.assertTrue(any(find.FTS_READ_FROM[:10] in u for u in asked),
                        "the re-read did not start at FTS_READ_FROM")

    def test_the_mark_never_moves_backwards(self):
        feed = Feed()
        out = self.run_module(feed, {"fts2": {"through": "2026-11-30T00:00:00Z"}},
                              now="2026-11-12T00:00:00Z")
        self.assertEqual(out["cursor"]["fts2"]["through"], "2026-11-30T00:00:00Z")

    def test_an_open_testing_notice_is_taken_and_an_awarded_one_is_put_aside(self):
        feed = Feed((lambda u: is_fts(u) and not is_probe(u),
                     lambda u: Answer(u, 200, pkg([TENDER, AWARDED]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual([r["key"] for r in out["records"]], ["ocds-h6vhtk-06857b"])
        self.assertTrue(any(k == "ocds-h6vhtk-06ab7a" and "not an open opportunity" in why
                            for k, why in self.log.skips))

    def test_the_buyers_email_goes_with_the_bid(self):
        feed = Feed((lambda u: is_fts(u) and not is_probe(u), lambda u: Answer(u, 200, pkg([TENDER]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"}, "cf2": "2026-11-11"})
        self.assertEqual(out["records"][0]["buyer"].get("email"), "hegarg@caerphilly.gov.uk")

    def test_a_notice_with_no_buyer_email_sends_the_name_alone(self):
        bare = json.loads(json.dumps(TENDER))
        for p in bare.get("parties") or []:
            (p.get("contactPoint") or {}).pop("email", None)
        feed = Feed((lambda u: is_fts(u) and not is_probe(u), lambda u: Answer(u, 200, pkg([bare]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"}, "cf2": "2026-11-11"})
        self.assertNotIn("email", out["records"][0]["buyer"])

    def test_a_platform_publishing_for_the_buyer_gives_no_email(self):
        r = {"parties": [
            {"id": "p1", "name": "Delta eSourcing", "roles": ["buyer"],
             "contactPoint": {"email": "help@delta-esourcing.com"}},
            {"id": "b1", "name": "Home Office", "roles": ["buyer"],
             "contactPoint": {"email": "QATProcurements@homeoffice.gov.uk"}}]}
        self.assertEqual(find.buyer_email(r), "QATProcurements@homeoffice.gov.uk")
        self.assertIsNone(find.buyer_email({"parties": [{"roles": ["buyer"],
                                                         "contactPoint": {"email": "not an email"}}]}))

    def test_the_home_office_notice_is_sent_again_once_with_the_buyers_email(self):
        day = lambda u: (not is_fts(u)) and "publishedFrom=2026-11-11&" in u and "stages=tender" in u
        feed = Feed((day, lambda u: Answer(u, 200, pkg([HOME_OFFICE]))))
        mark = {"fts2": {"through": "2026-11-12T00:00:00Z"}, "cf2": "2026-11-12"}
        out = self.run_module(feed, mark)
        sent = [r for r in out["records"] if r["key"] == HOME_OFFICE["ocid"]]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["buyer"]["email"], "QATProcurements@homeoffice.gov.uk")
        self.assertEqual(out["cursor"]["resent"], [HOME_OFFICE["ocid"]])
        again = Feed((day, lambda u: Answer(u, 200, pkg([HOME_OFFICE]))))
        out2 = self.run_module(again, out["cursor"])
        self.assertFalse(any(r["key"] == HOME_OFFICE["ocid"] for r in out2["records"]))
        self.assertFalse(any("publishedFrom=2026-11-11&" in u for u in again.asked))

    def test_a_resend_the_feed_did_not_answer_waits_for_the_next_run(self):
        day = lambda u: (not is_fts(u)) and "publishedFrom=2026-11-11&" in u
        feed = Feed((day, lambda u: Answer(u, 503, "")))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-12T00:00:00Z"}, "cf2": "2026-11-12"})
        self.assertNotIn(HOME_OFFICE["ocid"], out["cursor"].get("resent") or [])

    def test_an_open_notice_whose_deadline_has_passed_is_put_aside(self):
        """A feed keeps a notice 'active' until the award is published, months after bids
        closed (Social Security Scotland's testing framework: deadline 18.06.2026, still
        'active' in November). Such a notice is not an opportunity and is not taken."""
        stale = json.loads(json.dumps(TENDER))
        stale["tender"]["tenderPeriod"] = {"endDate": "2026-06-18T12:00:00+01:00"}
        feed = Feed((lambda u: is_fts(u) and not is_probe(u),
                     lambda u: Answer(u, 200, pkg([stale]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(out["records"], [])
        self.assertTrue(any(k == "ocds-h6vhtk-06857b" and "2026-06-18 has passed" in why
                            for k, why in self.log.skips))

    def test_the_same_notice_on_two_pages_is_taken_once(self):
        feed = Feed((lambda u: is_fts(u) and not is_probe(u),
                     lambda u: Answer(u, 200, pkg([TENDER, TENDER]))))
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(len(out["records"]), 1)

    def test_a_new_act_notice_with_one_code_has_that_code_as_its_main(self):
        """Procurement Act 2023 notices name no main code; their codes sit only in
        items[].additionalClassifications. Measured 23.11: 86% of the feed. A notice carrying
        the single code 72254 is a software testing procurement whatever its wording, and was
        dropped because the rule for the main code never saw a main code."""
        r = new_act_notice(["72254000"], "Secure Software Onboarding and Deployment Enablement RFI",
                           "Market engagement on onboarding and deployment of software.")
        self.assertEqual(find.main_cpv(r["tender"]), "72254000")
        c = find.classify(r, "find-a-tender")
        self.assertIsNotNone(c)
        self.assertEqual(c["tier"], 1)

    def test_a_new_act_notice_with_several_codes_names_no_main(self):
        """Several codes come in no meaningful order (measured: 72254 was listed first in
        three of fourteen such notices), so none of them is promoted to main."""
        r = new_act_notice(["45310000", "72254000"], "Control and Automation", "Site works.")
        self.assertEqual(find.main_cpv(r["tender"]), "")
        self.assertIsNone(find.classify(r, "find-a-tender"))

    def test_a_run_with_no_time_left_reads_nothing_and_keeps_its_place(self):
        """The budget is a wall clock, not a wish: a page is never begun without time to
        finish it, and the window it did not read stays open."""
        find.MIN_PAGE_S = 10 ** 6
        feed = Feed()
        out = self.run_module(feed, {"fts2": {"through": "2026-11-11T00:00:00Z"},
                                     "cf2": "2026-11-11"})
        self.assertEqual(feed.asked, [])
        self.assertEqual(out["cursor"]["fts2"]["through"], "2026-11-11T00:00:00Z")
        self.assertEqual(out["cursor"].get("cf2"), "2026-11-11")
        self.assertTrue(self.log.said("the run's time ran out"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
