from allauth.socialaccount.templatetags.socialaccount import provider_login_url
from django import template
from django.conf import settings

from ..operations import signup_open
from ..ui import fields, props

register = template.Library()


@register.simple_tag(takes_context=True)
def account_page(context, kind):
    title = {"login": "Sign in", "signup": "Create account", "closed": "Registration closed"}[kind]
    form = context.get("form")
    return props(
        context["request"],
        kind,
        title,
        {
            "signup": signup_open(),
            "form": fields(form) if form is not None else None,
            "next": context.get("redirect_field_value") or "",
            "providers": [
                {"name": provider, "url": provider_login_url(context, provider, process="login")}
                for provider in settings.SOCIALACCOUNT_PROVIDERS
            ]
            if kind == "login"
            else [],
        },
    )
