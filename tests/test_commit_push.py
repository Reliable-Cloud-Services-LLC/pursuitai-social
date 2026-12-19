"""The shared commit-and-push helper.

Three jobs write to develop — prepare (pending.json), publish (post log +
rotation state) and analytics (metrics). Each had its own copy of the push
logic, at three different levels of robustness:

  publish    rebase + retry + loud failure   (learned 2026-07-30)
  prepare    bare `git push`                 (lost the post on 2026-09-29)
  analytics  `git pull --rebase || true`     (the form publish replaced)

Prepare's bare push survived for two months because in normal operation it
is the only writer at that instant. It stopped being the only writer the
moment a queue blocked since 2026-09-24 was unblocked: the approved run's
publish pushed the post log while the newly-released run's prepare pushed
pending.json. That is the RECOVERY PATH from a blocked queue, so it recurs
every time a stale run is approved.

These tests drive the real script against real git repositories, rather
than grepping the workflow for reassuring words. A source scan would pass
against a script that does not work.
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "commit_and_push.sh")
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check,
                          capture_output=True, text=True)


def run_script(cwd, message, *paths, env=None):
    e = {**os.environ, "GITHUB_REF_NAME": "main", **(env or {})}
    return subprocess.run(["bash", SCRIPT, message, *paths],
                          cwd=cwd, capture_output=True, text=True, env=e)


@pytest.fixture
def repos(tmp_path):
    """A bare remote and two clones — the two concurrent jobs."""
    remote = tmp_path / "remote.git"
    git(str(tmp_path), "init", "--bare", "-b", "main", str(remote))
    clones = []
    for name in ("a", "b"):
        path = tmp_path / name
        git(str(tmp_path), "clone", str(remote), str(path))
        git(str(path), "config", "user.email", "t@t")
        git(str(path), "config", "user.name", "t")
        clones.append(str(path))
    seed = clones[0]
    os.makedirs(os.path.join(seed, "content"), exist_ok=True)
    open(os.path.join(seed, "content", "pending.json"), "w").write("{}")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "seed")
    git(seed, "push", "-u", "origin", "main")
    git(clones[1], "pull")
    return clones


def test_a_plain_commit_lands(repos):
    a, _ = repos
    open(os.path.join(a, "content", "pending.json"), "w").write('{"x":1}')
    r = run_script(a, "prepare", "content/pending.json")
    assert r.returncode == 0, r.stderr
    assert "pushed on attempt 1" in r.stdout


def test_a_commit_survives_a_concurrent_push(repos):
    """THE regression. Another job pushed between our checkout and our push
    — the exact shape of the 2026-09-29 failure."""
    a, b = repos
    open(os.path.join(b, "other.txt"), "w").write("from the other job")
    git(b, "add", "-A")
    git(b, "commit", "-m", "post log")
    git(b, "push")

    open(os.path.join(a, "content", "pending.json"), "w").write('{"x":1}')
    r = run_script(a, "prepare 2026-09-29", "content/pending.json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rebasing onto" in r.stdout

    git(a, "fetch", "origin")
    log = git(a, "log", "--oneline", "origin/main").stdout
    assert "prepare 2026-09-29" in log, "our commit was lost"
    assert "post log" in log, "we clobbered the other job's commit"


def test_a_dirty_tree_does_not_block_the_rebase(repos):
    """The publish job syncs the bucket into its own working tree before
    committing, so the retry must not require a clean one. A plain rebase
    aborts with 'cannot rebase: You have unstaged changes' — which is how
    the 2026-07-30 run lost its push."""
    a, b = repos
    open(os.path.join(b, "other.txt"), "w").write("concurrent")
    git(b, "add", "-A")
    git(b, "commit", "-m", "concurrent")
    git(b, "push")

    # a tracked file left modified and deliberately NOT part of the commit
    tracked = os.path.join(a, "content", "pending.json")
    open(tracked, "w").write('{"committed": true}')
    git(a, "add", "content/pending.json")
    git(a, "commit", "-m", "staged separately")
    open(os.path.join(a, "dirty.txt"), "w").write("untracked churn")
    open(tracked, "w").write('{"dirtied": "after"}')

    os.makedirs(os.path.join(a, "logs"), exist_ok=True)
    open(os.path.join(a, "logs", "metrics.jsonl"), "w").write("{}\n")
    r = run_script(a, "post log", "content", "logs")
    assert r.returncode == 0, r.stdout + r.stderr


def test_nothing_to_commit_is_a_success_not_a_failure(repos):
    """prepare legitimately has nothing to add when the post is unchanged.
    Exiting non-zero there would fail a healthy run."""
    a, _ = repos
    r = run_script(a, "prepare", "content/pending.json")
    assert r.returncode == 0
    assert "nothing to commit" in r.stdout


def test_a_missing_path_is_not_a_failure(repos):
    """publish deletes pending.json and analytics writes only metrics, so a
    named path that does not exist this run is normal.

    It must not take the paths that DO exist with it. `git add` aborts the
    whole command when one pathspec matches nothing, and the old `|| true`
    then reported "nothing to commit" while the real change stayed
    untracked. That is the 2026-11-16 awards failure, with `logs` standing
    in for the cursor file that was never written."""
    a, _ = repos
    open(os.path.join(a, "content", "pending.json"), "w").write('{"x":2}')
    r = run_script(a, "post log", "content", "logs")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "absent, not part of this commit: logs" in r.stdout
    git(a, "fetch", "origin")
    landed = git(a, "show", "origin/main:content/pending.json").stdout
    assert landed == '{"x":2}'


def test_every_named_path_absent_is_still_a_success(repos):
    """An approve that refused, with nothing posted, names files that were
    never in the tree. That is "nothing to commit", not a second failure."""
    a, _ = repos
    r = run_script(a, "award post log",
                   "content/awards_pending.json",
                   "content/awards_approved.json",
                   "logs/award_posted.jsonl")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "nothing to commit" in r.stdout
    assert "absent, not part of this commit: content/awards_pending.json" in r.stdout


def test_awards_prepare_lands_the_queue_when_the_cursor_was_not_written(repos):
    """The handoff. Prepare writes the queue and names the cursor and the
    skip log too. On a day the cursor stays put those files do not exist.
    The queue still has to reach the branch, byte for byte, because publish
    checks the branch out and hashes whatever is there."""
    a, b = repos
    payload = '{"date":"2026-11-16","posts":[{"id":"page-1"}]}\n'
    os.makedirs(os.path.join(a, "content"), exist_ok=True)
    with open(os.path.join(a, "content", "awards_pending.json"), "w") as handle:
        handle.write(payload)
    r = run_script(
        a, "awards prepare 2026-11-16",
        "content/awards_pending.json",
        "logs/award_cursor.json",
        "logs/award_skipped.jsonl")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "nothing to commit" not in r.stdout
    assert "absent, not part of this commit: logs/award_cursor.json" in r.stdout
    assert "absent, not part of this commit: logs/award_skipped.jsonl" in r.stdout
    assert "pushed on attempt 1" in r.stdout

    git(b, "pull")
    landed = open(os.path.join(b, "content", "awards_pending.json"), "rb").read()
    assert landed == payload.encode()


def test_a_cursor_advance_with_no_queue_still_lands(repos):
    """A page that is already handled writes the cursor and removes the
    queue. The missing queue must not swallow the cursor."""
    a, b = repos
    os.makedirs(os.path.join(a, "logs"), exist_ok=True)
    cursor = '{"since":"next-cursor"}\n'
    with open(os.path.join(a, "logs", "award_cursor.json"), "w") as handle:
        handle.write(cursor)
    r = run_script(
        a, "awards prepare 2026-11-16",
        "content/awards_pending.json",
        "logs/award_cursor.json",
        "logs/award_skipped.jsonl")
    assert r.returncode == 0, r.stdout + r.stderr
    git(b, "pull")
    landed = open(os.path.join(b, "logs", "award_cursor.json")).read()
    assert landed == cursor
    assert not os.path.exists(os.path.join(b, "content", "awards_pending.json"))


def test_award_publish_commits_the_log_after_the_queue_is_deleted(repos):
    """The dedupe log is the only record that an award was posted. Publish
    deletes the queue first. That deletion, and a cursor that was not
    written, must not keep the log off the branch — the next run would
    post the same award again."""
    a, b = repos
    os.makedirs(os.path.join(a, "content"), exist_ok=True)
    with open(os.path.join(a, "content", "awards_pending.json"), "w") as handle:
        handle.write('{"posts":[{"id":"page-1"}]}\n')
    with open(os.path.join(a, "content", "awards_approved.json"), "w") as handle:
        handle.write("{}\n")
    git(a, "add", "-A")
    git(a, "commit", "-m", "queue")
    git(a, "push")
    git(b, "pull")

    os.remove(os.path.join(b, "content", "awards_pending.json"))
    os.remove(os.path.join(b, "content", "awards_approved.json"))
    os.makedirs(os.path.join(b, "logs"), exist_ok=True)
    with open(os.path.join(b, "logs", "award_posted.jsonl"), "w") as handle:
        handle.write('{"id":"page-1"}\n')
    r = run_script(
        b, "award post log 2026-11-16",
        "content/awards_pending.json",
        "content/awards_approved.json",
        "logs/award_posted.jsonl",
        "logs/award_cursor.json",
        "logs/award_skipped.jsonl")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "absent, not part of this commit: logs/award_cursor.json" in r.stdout

    git(a, "pull")
    assert not os.path.exists(os.path.join(a, "content", "awards_pending.json"))
    assert not os.path.exists(os.path.join(a, "content", "awards_approved.json"))
    assert open(os.path.join(a, "logs", "award_posted.jsonl")).read() == (
        '{"id":"page-1"}\n')


def test_a_missing_pathspec_is_not_swallowed_by_one_git_add():
    """The one-liner is the bug. A source scan is not the test above, but
    putting the one-liner back would make that test fail only after
    someone also deleted it — this names the line that has to stay gone."""
    script = open(SCRIPT).read()
    assert 'git add -A -- "$@" || true' not in script


STALE_AWARD_MSG = (
    "develop moved during award prepare (award files changed upstream); "
    "start a new run with Run workflow, not Re-run jobs."
)
AWARD_PREPARE_GUARD = {"AWARD_PREPARE_STALE_GUARD": "1"}


def assert_not_mid_rebase(repo):
    merge = git(repo, "rev-parse", "--git-path", "rebase-merge").stdout.strip()
    apply = git(repo, "rev-parse", "--git-path", "rebase-apply").stdout.strip()
    assert not os.path.isdir(os.path.join(repo, merge))
    assert not os.path.isdir(os.path.join(repo, apply))


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)


def seed_award_files(repo):
    _write(os.path.join(repo, "content", "awards_pending.json"),
           '{"posts":[{"id":"old"}]}\n')
    _write(os.path.join(repo, "logs", "award_posted.jsonl"),
           '{"id":"already"}\n')
    _write(os.path.join(repo, "logs", "award_cursor.json"),
           '{"since":"cursor-1"}\n')


def test_award_prepare_guard_does_not_affect_a_fast_forward_push(repos):
    """The guard only matters once a push is rejected. A clean push of a
    fresh queue still lands on the first attempt."""
    a, _ = repos
    _write(os.path.join(a, "content", "awards_pending.json"), "{}\n")
    r = run_script(a, "awards prepare", "content/awards_pending.json",
                   env=AWARD_PREPARE_GUARD)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "pushed on attempt 1" in r.stdout
    assert STALE_AWARD_MSG not in r.stdout


def test_award_prepare_still_rebases_an_unrelated_upstream_commit(repos):
    """daily.yml moving pending.json, or any other non-award commit, must
    not make prepare throw away a queue that was built from current award
    files. The guard rebases those, same as a caller without it."""
    a, b = repos
    open(os.path.join(b, "notes.txt"), "w").write("daily metrics, not awards\n")
    git(b, "add", "-A")
    git(b, "commit", "-m", "unrelated")
    git(b, "push")

    payload = '{"posts":[{"id":"fresh"}]}\n'
    _write(os.path.join(a, "content", "awards_pending.json"), payload)
    r = run_script(
        a, "awards prepare fresh",
        "content/awards_pending.json",
        "logs/award_cursor.json",
        env=AWARD_PREPARE_GUARD)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rebasing onto" in r.stdout
    assert STALE_AWARD_MSG not in r.stdout
    git(b, "pull")
    assert open(os.path.join(b, "content", "awards_pending.json")).read() == payload
    assert open(os.path.join(b, "notes.txt")).read() == (
        "daily metrics, not awards\n")


def test_award_prepare_rebases_a_skip_log_change(repos):
    """logs/award_skipped.jsonl is named by prepare but is not one of the
    three files the guard treats as the queue's inputs. A skip-log commit
    upstream still rebases."""
    a, b = repos
    _write(os.path.join(a, "logs", "award_skipped.jsonl"), '{"id":"skip"}\n')
    git(a, "add", "-A")
    git(a, "commit", "-m", "seed skip")
    git(a, "push")
    git(b, "pull")

    with open(os.path.join(b, "logs", "award_skipped.jsonl"), "a") as handle:
        handle.write('{"id":"skip-2"}\n')
    git(b, "add", "-A")
    git(b, "commit", "-m", "another skip")
    git(b, "push")

    payload = '{"posts":[{"id":"fresh"}]}\n'
    _write(os.path.join(a, "content", "awards_pending.json"), payload)
    r = run_script(
        a, "awards prepare fresh",
        "content/awards_pending.json",
        "logs/award_skipped.jsonl",
        env=AWARD_PREPARE_GUARD)
    assert r.returncode == 0, r.stdout + r.stderr
    assert STALE_AWARD_MSG not in r.stdout
    git(b, "pull")
    assert open(os.path.join(b, "content", "awards_pending.json")).read() == payload
    assert "skip-2" in open(os.path.join(b, "logs", "award_skipped.jsonl")).read()


@pytest.mark.parametrize("mutate", ["pending", "posted", "cursor"])
def test_award_prepare_refuses_to_rebase_onto_award_file_changes(repos, mutate):
    """2026-12-16. Publish deleted content/awards_pending.json and appended
    logs/award_posted.jsonl while prepare was still holding the checkout
    it started from. Rebasing would replay a queue built from that stale
    log and conflict (modify/delete) on the queue file. Do not rebase.
    Any one of the three award files moving is enough — the queue, the
    posted log, or the cursor."""
    a, b = repos
    seed_award_files(a)
    git(a, "add", "-A")
    git(a, "commit", "-m", "seed awards")
    git(a, "push")
    git(b, "pull")

    if mutate == "pending":
        os.remove(os.path.join(b, "content", "awards_pending.json"))
        open(os.path.join(b, "notes.txt"), "w").write("same upstream commit\n")
    elif mutate == "posted":
        with open(os.path.join(b, "logs", "award_posted.jsonl"), "a") as handle:
            handle.write('{"id":"just-posted"}\n')
    else:
        _write(os.path.join(b, "logs", "award_cursor.json"),
               '{"since":"cursor-2"}\n')
    git(b, "add", "-A")
    git(b, "commit", "-m", "upstream award change")
    git(b, "push")

    # Stale prepare rewrites the queue from the checkout it started with.
    _write(os.path.join(a, "content", "awards_pending.json"),
           '{"posts":[{"id":"old"},{"id":"requeued"}]}\n')
    r = run_script(
        a, "awards prepare stale",
        "content/awards_pending.json",
        "logs/award_posted.jsonl",
        "logs/award_cursor.json",
        env=AWARD_PREPARE_GUARD)
    assert r.returncode != 0, r.stdout + r.stderr
    assert STALE_AWARD_MSG in r.stdout
    assert "rebasing onto" not in r.stdout
    assert "pushed on attempt" not in r.stdout
    assert_not_mid_rebase(a)
    assert git(a, "status", "--porcelain").stdout == ""

    git(a, "fetch", "origin")
    log = git(a, "log", "--oneline", "origin/main").stdout
    assert "awards prepare stale" not in log
    assert "upstream award change" in log
    if mutate == "pending":
        missing = git(a, "cat-file", "-e",
                      "origin/main:content/awards_pending.json", check=False)
        assert missing.returncode != 0
        assert "same upstream commit" in git(
            a, "show", "origin/main:notes.txt").stdout


def test_without_the_guard_an_award_file_change_still_rebases(repos):
    """daily.yml and the award publish log call this script with the guard
    unset. An upstream award-file commit must not stop their push."""
    a, b = repos
    _write(os.path.join(a, "logs", "award_posted.jsonl"), '{"id":"one"}\n')
    git(a, "add", "-A")
    git(a, "commit", "-m", "seed log")
    git(a, "push")
    git(b, "pull")

    with open(os.path.join(b, "logs", "award_posted.jsonl"), "a") as handle:
        handle.write('{"id":"two"}\n')
    git(b, "add", "-A")
    git(b, "commit", "-m", "publish log")
    git(b, "push")

    open(os.path.join(a, "content", "pending.json"), "w").write('{"x":1}\n')
    r = run_script(a, "prepare 2026-12-16", "content/pending.json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rebasing onto" in r.stdout
    assert STALE_AWARD_MSG not in r.stdout
    git(a, "fetch", "origin")
    log = git(a, "log", "--oneline", "origin/main").stdout
    assert "prepare 2026-12-16" in log
    assert "publish log" in log


def _diverge_mentions(repos):
    """Same line of linkedin_mentions.json edited on both sides, so a
    rebase conflicts. That file is committed by award prepare and is not
    one of the three guarded paths, so the pre-check lets the rebase
    start."""
    a, b = repos
    _write(os.path.join(a, "content", "linkedin_mentions.json"),
           '{"org":"seed"}\n')
    git(a, "add", "-A")
    git(a, "commit", "-m", "mentions")
    git(a, "push")
    git(b, "pull")
    _write(os.path.join(b, "content", "linkedin_mentions.json"),
           '{"org":"upstream"}\n')
    git(b, "add", "-A")
    git(b, "commit", "-m", "edit mentions")
    git(b, "push")
    _write(os.path.join(a, "content", "linkedin_mentions.json"),
           '{"org":"prepare"}\n')
    return a, b


def test_award_prepare_aborts_a_rebase_conflict(repos):
    """The pre-check covers the three award files. A conflict on anything
    else still has to abort the rebase before exiting, with the same
    message — a rebase left in progress is not a clean failure."""
    a, b = _diverge_mentions(repos)
    r = run_script(
        a, "awards prepare conflict",
        "content/linkedin_mentions.json",
        env=AWARD_PREPARE_GUARD)
    assert r.returncode != 0, r.stdout + r.stderr
    assert STALE_AWARD_MSG in r.stdout
    assert_not_mid_rebase(a)
    assert git(a, "status", "--porcelain").stdout == ""
    assert git(a, "log", "-1", "--format=%s").stdout.strip() == (
        "awards prepare conflict")
    git(a, "fetch", "origin")
    log = git(a, "log", "--oneline", "origin/main").stdout
    assert "awards prepare conflict" not in log
    assert "edit mentions" in log
    assert git(a, "show", "origin/main:content/linkedin_mentions.json").stdout == (
        '{"org":"upstream"}\n')


def test_a_rebase_conflict_without_the_guard_keeps_the_existing_error(repos):
    """daily.yml hits this same helper. A conflict there still reports the
    rebase failure it reported before the award-prepare guard existed."""
    a, _ = _diverge_mentions(repos)
    r = run_script(a, "prepare conflict", "content/linkedin_mentions.json")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "rebase onto origin/main failed" in r.stdout
    assert STALE_AWARD_MSG not in r.stdout
    merge = git(a, "rev-parse", "--git-path", "rebase-merge").stdout.strip()
    apply = git(a, "rev-parse", "--git-path", "rebase-apply").stdout.strip()
    assert os.path.isdir(os.path.join(a, merge)) or os.path.isdir(
        os.path.join(a, apply))


def test_an_unlandable_push_fails_loudly(repos):
    """Negative control on the whole point: silence is what cost the
    2026-07-30 post log. A push that cannot land must fail the step."""
    a, _ = repos
    open(os.path.join(a, "content", "pending.json"), "w").write('{"x":3}')
    git(a, "remote", "set-url", "origin", str(tmp := "/nonexistent/remote.git"))
    r = run_script(a, "prepare", "content/pending.json",
                   env={"PUSH_FAILURE_HINT": "the day is lost"})
    assert r.returncode != 0
    assert "::error::" in r.stdout
    assert "the day is lost" in r.stdout
    del tmp


# ---------- every writer uses it ----------

def workflow_text():
    out = {}
    for f in sorted(os.listdir(WORKFLOWS)):
        if f.endswith((".yml", ".yaml")):
            out[f] = open(os.path.join(WORKFLOWS, f)).read()
    return out


def test_the_stale_award_guard_is_only_on_award_prepare():
    """daily.yml and analytics.yml rebase through this script. Turning the
    guard on for them would drop a post log whenever an award file happened
    to move. Publish's award log commit is the other awards.yml caller and
    must stay off too — that commit is what records the post."""
    texts = workflow_text()
    assert "AWARD_PREPARE_STALE_GUARD" not in texts["daily.yml"]
    assert "AWARD_PREPARE_STALE_GUARD" not in texts["analytics.yml"]
    publish = texts["awards.yml"].split("\n  publish:\n", 1)[1]
    assert "AWARD_PREPARE_STALE_GUARD" not in publish


def test_no_workflow_pushes_without_the_helper():
    """The invariant that failed: one writer missing the lesson another had
    already learned. `git push` appearing anywhere but the helper means a
    fourth copy of this logic has started drifting."""
    offenders = [f for f, text in workflow_text().items()
                 if any(line.strip().startswith("git push")
                        for line in text.splitlines())]
    assert not offenders, \
        f"{offenders} push directly — use scripts/commit_and_push.sh"


def test_the_swallowing_form_is_not_reintroduced():
    for f, text in workflow_text().items():
        # Comment lines only DESCRIBE the old form — the explanation of why
        # it was removed necessarily quotes it.
        live = "\n".join(l for l in text.splitlines()
                          if not l.strip().startswith("#"))
        assert "git pull --rebase || true" not in live, \
            f"{f}: the swallowed-failure form is back"
    script = open(SCRIPT).read()
    for swallow in ("git push || true", "git push || echo",
                    "git commit -m \"$MESSAGE\" || "):
        assert swallow not in script, f"{swallow!r} swallows a real failure"


@pytest.mark.parametrize("workflow,message", [
    ("daily.yml", "prepare"),
    ("daily.yml", "post log"),
    ("analytics.yml", "metrics"),
    ("awards.yml", "awards prepare"),
    ("awards.yml", "award post log"),
])
def test_each_writer_routes_through_the_helper(workflow, message):
    text = workflow_text()[workflow]
    assert f'commit_and_push.sh "{message}' in text


def test_every_caller_supplies_a_failure_hint():
    """The generic error says a push failed; the hint says what it COST.
    'the rotation will duplicate this topic' is what makes the operator act
    tonight rather than tomorrow."""
    for f, text in workflow_text().items():
        calls = sum(1 for line in text.splitlines()
                    if line.strip().startswith("run:")
                    and "commit_and_push.sh" in line)
        assert text.count("PUSH_FAILURE_HINT") == calls, \
            f"{f}: {calls} call(s) but not all have a PUSH_FAILURE_HINT"


def test_the_helper_is_executable():
    assert os.access(SCRIPT, os.X_OK), "workflows invoke it directly"
