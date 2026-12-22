# shellcheck shell=bash
# Release-tag lookups shared by release.sh, publish-release.sh and previous-release-tag.sh.
#
# Sourced, never executed (mode 100644):
#   source "$script_dir/lib/release-tags.sh"
#
# Only tags in a commit's own history count as its release baseline. A tag that exists in the
# repository but sits on history the commit does not share (for example after `main` was
# rewritten) must never set the baseline: `git log <that tag>..HEAD` would list every commit
# back to the root and inflate the bump.
#
#   reachable_release_tags <rev>
#     Prints every bare-semver tag (^[0-9]+\.[0-9]+\.[0-9]+$) reachable from <rev>, ascending
#     by version (`sort -V`), one per line. Prints nothing when there is none.
#
#   highest_reachable_release_tag <rev>
#     Prints the highest of those, or nothing.
#
#   release_tag_exists <version>
#     Returns 0 when a tag named <version> exists in the local repository, anywhere in it.
#
#   next_free_version <version>
#     Prints <version>, or, when a tag of that name already exists anywhere, the first higher
#     patch version that is not yet a tag. A stray tag on unrelated history can therefore never
#     be reused or overwritten.

if [[ -n "${RELEASE_TAGS_LIB_LOADED:-}" ]]; then
  return 0
fi
RELEASE_TAGS_LIB_LOADED=1

readonly RELEASE_TAG_PATTERN='^[0-9]+\.[0-9]+\.[0-9]+$'

reachable_release_tags() {
  local rev="$1"
  git tag --merged "$rev" --list | { grep -E "$RELEASE_TAG_PATTERN" || true; } | sort -V
}

highest_reachable_release_tag() {
  local rev="$1"
  reachable_release_tags "$rev" | tail -n 1
}

release_tag_exists() {
  local version="$1"
  git rev-parse --quiet --verify "refs/tags/$version" > /dev/null
}

next_free_version() {
  local version="$1"
  local major minor patch
  IFS=. read -r major minor patch <<< "$version"
  while release_tag_exists "$major.$minor.$patch"; do
    patch=$((patch + 1))
  done
  printf '%s.%s.%s\n' "$major" "$minor" "$patch"
}
