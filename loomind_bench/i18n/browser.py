"""The small browser catalog is rendered from the same gettext translations as SSR."""


def browser_messages(ctx):
    _ = ctx.gettext
    return {"characters": _("Characters"), "saved": _("Changes saved"), "released": _("Claim released"),
            "force_confirm": _("Confirm force release?"), "force_release": _("Force release"),
            "failed": _("The operation failed. Please try again."),
            "live": _("Live connection"), "reconnecting": _("Reconnecting"),
            "draft_unavailable": _("Your draft could not be kept in this browser. Save your work before leaving this page.")}
