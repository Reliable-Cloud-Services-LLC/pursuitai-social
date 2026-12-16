#!/usr/bin/env bash
# Commit the given paths and land them on the branch, surviving a
# concurrent push.
#
#   commit_and_push.sh "<message>" <path> [<path>...]
#
# WHY THIS IS SHARED RATHER THAN WRITTEN TWICE
#
# The publish job learned this on 2026-07-30: a bare `git push` loses the
# commit whenever develop moved while the job was running, and the job
# deliberately dirties its own tree, so the retry cannot assume a clean
# one. That fix was applied to publish and NOT to prepare, which kept a
# bare `git push`.
#
# Prepare survived anyway, because in normal operation it is the only
# writer at that moment. That stopped being true on 2026-09-29: a run that
# had been parked at the approval gate since the 24th was approved, and its
# publish job pushed the post log at the same moment the newly-unblocked
# run's prepare pushed pending.json. Prepare lost the race and the day's
# post was lost with it.
#
# That is not a freak collision — it is the RECOVERY PATH from a blocked
# queue, so it recurs every time a stale run is approved. Two copies of
# this logic is what let one of them miss a lesson the other had already
# learned, so there is now one copy.
#
# AWARDS PREPARE, 2026-12-16
#
# Run 49732300130 sat in the award-posts queue from 1:08 AM ET while an
# earlier publish waited on approval. Prepare then built a queue from
# that morning's award log and the rebase hit modify/delete on
# content/awards_pending.json — publish had deleted it in 5ae2e8a after
# posting. Checking out the branch tip is the workflow's job. This
# script's job, only when AWARD_PREPARE_STALE_GUARD=1 (awards.yml
# prepare, not daily.yml and not the award publish log): if a rejected
# push finds content/awards_pending.json, logs/award_posted.jsonl, or
# logs/award_cursor.json changed on origin since the commit this process
# started from, do not rebase that queue onto them. A rebase that
# conflicts anyway is aborted first. Unrelated upstream commits still
# rebase, which is what every other caller depends on.
set -euo pipefail

MESSAGE="$1"
shift

# Exact operator instruction. Both abort paths print this and nothing
# softer: Re-run jobs would reuse this run.
AWARD_PREPARE_MOVED_MSG="develop moved during award prepare (award files changed upstream); start a new run with Run workflow, not Re-run jobs."

# The checkout this job started from. Award prepare compares origin
# against this, not against the commit we are about to create — that
# commit is the queue built from these trees.
base_commit="$(git rev-parse HEAD)"

git config user.name "pursuitai-bot"
git config user.email "bot@pursuitai.net"

# A path that does not exist this run is normal. Prepare names the cursor
# and the skip log even on a day it did not write them. Publish names the
# queue after deleting it, and the award log is the path that has to land.
#
# `git add` does not skip a missing path. One pathspec that matches nothing
# aborts the whole command and stages nothing — including the files that
# do exist. `|| true` then turned that abort into "nothing to commit" and
# a green step. That is how awards prepare on 2026-11-13 and 2026-11-16
# left content/awards_pending.json off develop: logs/award_cursor.json was
# not written (the cursor stays put while eligible awards remain), git add
# died on that pathspec, and the queue file sat untracked. Publish checked
# the branch out and had nothing to approve. The same abort would drop
# logs/award_posted.jsonl the moment the queue file was already gone, and
# the next run would post the award again.
#
# So: stage a path that is on disk, or that git already tracks (a deletion
# has to be recorded). Skip a path that is neither, and say so. A real
# `git add` failure — an ignored file, a bad index — still fails the step.
to_add=()
for path in "$@"; do
  if [ -e "$path" ] || git ls-files --error-unmatch -- "$path" >/dev/null 2>&1; then
    to_add+=("$path")
  else
    echo "absent, not part of this commit: $path"
  fi
done

if [ "${#to_add[@]}" -eq 0 ]; then
  echo "nothing to commit"
  exit 0
fi

git add -A -- "${to_add[@]}" || {
  echo "::error::could not stage: ${to_add[*]}"
  echo "::error::${PUSH_FAILURE_HINT:-Fix the branch by hand.}"
  exit 1
}

if git diff --cached --quiet; then
  echo "nothing to commit"
  exit 0
fi
git commit -m "$MESSAGE"

branch="${GITHUB_REF_NAME:-$(git rev-parse --abbrev-ref HEAD)}"
for attempt in 1 2 3; do
  if git push; then
    echo "pushed on attempt $attempt"
    exit 0
  fi
  echo "push rejected (attempt $attempt) — fetching origin/$branch"
  # Guarded: `set -e` would otherwise abort the script the instant the
  # remote is unreachable, skipping every ::error:: below it and failing
  # SILENTLY — which is the one outcome this helper exists to prevent.
  git fetch origin "$branch" || {
    echo "::error::could not fetch origin/$branch to rebase '$MESSAGE'."
    echo "::error::${PUSH_FAILURE_HINT:-Fix the branch by hand.}"
    exit 1
  }
  # Award prepare computed its queue from base_commit. Replaying that
  # commit on top of an upstream change to the queue, the posted log, or
  # the cursor would land a stale queue (or die on modify/delete). Stop
  # before the rebase. Other callers leave the guard unset and fall
  # through, including when those same files moved.
  if [ "${AWARD_PREPARE_STALE_GUARD:-}" = "1" ]; then
    changed="$(git diff --name-only "$base_commit" "origin/$branch" -- \
      content/awards_pending.json \
      logs/award_posted.jsonl \
      logs/award_cursor.json)" || {
      echo "::error::could not compare award files on origin/$branch"
      echo "::error::with $base_commit. ${PUSH_FAILURE_HINT:-Fix the branch by hand.}"
      exit 1
    }
    if [ -n "$changed" ]; then
      echo "award files changed on origin/$branch since $base_commit:"
      echo "$changed"
      echo "::error::${AWARD_PREPARE_MOVED_MSG}"
      exit 1
    fi
  fi
  echo "rebasing onto origin/$branch"
  # --autostash because the publish job syncs the bucket INTO the working
  # tree before this runs. Any tracked file that sync touches leaves the
  # tree dirty, and a plain rebase then aborts with "cannot rebase: You
  # have unstaged changes" — which is how the 2026-07-30 run lost its push.
  # The retry must not depend on a clean tree, because a caller may
  # deliberately have dirtied it.
  git rebase --autostash "origin/$branch" || {
    # A conflict leaves the rebase in progress. Award prepare must not
    # stay there: abort, then the same instruction as the pre-check.
    # Other callers keep the older error and do not abort — that is the
    # behavior daily.yml and the award post log already depend on.
    rebase_merge="$(git rev-parse --git-path rebase-merge)"
    rebase_apply="$(git rev-parse --git-path rebase-apply)"
    if [ "${AWARD_PREPARE_STALE_GUARD:-}" = "1" ] && \
       { [ -d "$rebase_merge" ] || [ -d "$rebase_apply" ]; }; then
      git rebase --abort || true
      echo "::error::${AWARD_PREPARE_MOVED_MSG}"
      exit 1
    fi
    echo "::error::rebase onto origin/$branch failed; '$MESSAGE' could not"
    echo "::error::be saved. ${PUSH_FAILURE_HINT:-Fix the branch by hand.}"
    exit 1
  }
done
echo "::error::could not push '$MESSAGE' after 3 attempts."
echo "::error::${PUSH_FAILURE_HINT:-Fix the branch by hand.}"
exit 1
