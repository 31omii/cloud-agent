import re
from decimal import Decimal

from django import forms

from .models import Organization, Project, Role


class TeamForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name", "slug"]

    def clean_slug(self):
        value = self.cleaned_data["slug"].lower()
        if not re.fullmatch(r"[a-z0-9-]+", value):
            raise forms.ValidationError("Use letters, numbers and hyphens.")
        return value


class InviteForm(forms.Form):
    role = forms.ChoiceField(choices=Role.choices, initial=Role.MEMBER)
    email = forms.EmailField(required=False, label="Verified email (optional)", max_length=254)


class Lines(forms.CharField):
    def __init__(self, **kwargs):
        super().__init__(required=False, widget=forms.Textarea(attrs={"rows": 2}), **kwargs)

    def prepare_value(self, value):
        return "\n".join(value) if isinstance(value, list) else value

    def clean(self, value):
        lines = [line.strip() for line in super().clean(value).splitlines() if line.strip()]
        if len(lines) > 50 or any(len(line) > 500 for line in lines):
            raise forms.ValidationError("Use at most 50 lines and 500 characters per line.")
        return lines


class ProjectForm(forms.ModelForm):
    install_commands = Lines(label="Install commands")
    startup_commands = Lines()
    migration_commands = Lines()
    allowed_file_patterns = Lines()
    required_services = forms.MultipleChoiceField(
        choices=[(v, v) for v in ("postgres", "redis", "mysql")],
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    instructions = forms.CharField(
        required=False, max_length=50000, widget=forms.Textarea(attrs={"rows": 3})
    )
    dev_server_port = forms.IntegerField(min_value=1, max_value=65535, initial=3000)
    max_minutes = forms.IntegerField(min_value=5, max_value=480, initial=60)
    budget_usd = forms.DecimalField(
        min_value=Decimal("0.10"), max_value=100, decimal_places=2, initial=5
    )

    class Meta:
        model = Project
        fields = [
            "name",
            "instructions",
            "install_commands",
            "migration_commands",
            "startup_commands",
            "allowed_file_patterns",
            "required_services",
            "dev_server_port",
            "max_minutes",
            "budget_usd",
        ]

    def __init__(self, *args, catalog=None, **kwargs):
        super().__init__(*args, **kwargs)
        if catalog is not None:
            self.fields["repository"] = forms.ChoiceField(
                choices=[(r["name"], r["name"]) for r in catalog]
            )
            self.order_fields(["name", "repository"])


def valid_env(value):
    keys = set()
    for line in value.splitlines():
        key, sep, _ = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in keys:
            return False
        keys.add(key)
    return bool(keys) and len(value) <= 50000
