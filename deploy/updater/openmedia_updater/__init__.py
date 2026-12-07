"""OpenMedia automatic updater (feature 010).

Host-side, standard library only. It keeps the operator's 008 Compose deployment on the
newest accepted release, verifies every candidate with the verifier installed beside it, and
rolls back to the previous digest when the candidate does not stay healthy. See
``specs/010-automatic-updates/`` for the spec, plan and contracts.
"""

IMAGE = "ghcr.io/hman-pro/openmedia"
REPOSITORY = "hman-pro/openmedia"
