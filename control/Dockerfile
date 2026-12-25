# The glibc control for `just collation-proof`: Debian's postgres image of the supported major, loaded
# with the same rows as the proof, whose text order must differ from musl's so the probe is shown to
# tell the two libcs apart. It never ships and is never built; this file exists so the control has a
# digest pin that moves with the base. Dependabot's docker ecosystem reads it (directory /control)
# and bumps the tag and manifest digest together, like the base in the root Dockerfile.
# release/18 has no such file yet: its control floats (CONTROL_IMAGE default) until a backport adds
# control/Dockerfile with postgres:18 by digest and a /control Dependabot entry for that branch.
# The digest is the multi-platform index's, not one platform's. Keep the Debian (glibc) tag:
# an Alpine tag would make the control order text like the image and fail the proof.
FROM postgres:19@sha256:a3b48114862b375a73475637947e96ac529f8833eb805f85e9b3c7257e5f03e8
