# The second baseline of `just collation-proof`: v19.0.3, the last released GrooveMap image with pgvector
# 0.8 (0.8.7), by tag and index digest. Servers still on it, or on the v18 line, hold data that version
# wrote, so the extension update from 0.8 stays proven after baseline/Dockerfile moves to a release with
# the candidate's own pgvector. It is never built and never ships. Nothing bumps it, on purpose: Dependabot
# reads /baseline, not this folder. Drop it when no supported server can be on pgvector 0.8 (v18 support
# ends 2027-03-31).
FROM ghcr.io/groovemap-music/postgres:v19.0.3@sha256:58daa94571f78c5a787a5bf5be7f1e54f50b64637265ddfa5ee887d2236ab5d4
