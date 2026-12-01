"""Small overrides for this site (level 2, §5B.1), loaded only when the site is configured.

Define only the hook points you need; any other public name is an error (prefix helpers with _).

    def before_submit(spec):        # the neutral job spec -> the spec, changed, or raise to refuse
    def map_state(raw_state, job):  # -> a plain-language sentence, or None to keep the default
    def doctor_checks():            # -> extra checks too complex for pack/checks.yaml
    def transfer_routes():          # -> extra data mover routes
"""

plugin_api = 1
