from django import forms
from django.contrib import admin

from backend.errors import Problem
from backend.accounts.models import Limits
from backend.providers.models import Model, Provider
from backend.billing.models import Usage
from backend.providers.services import seal


class ProviderForm(forms.ModelForm):
    new_key = forms.CharField(label="替换平台 API Key", required=False, widget=forms.PasswordInput)
    clear_key = forms.BooleanField(label="清除平台密钥", required=False)

    class Meta:
        model = Provider
        fields = ["name", "base_url", "enabled"]

    def clean(self):
        data = super().clean() or {}
        if data.get("new_key"):
            try:
                self.instance.platform = seal(data["new_key"])
            except Problem as exc:
                raise forms.ValidationError(str(exc))
        elif data.get("clear_key"):
            self.instance.platform = ""
        return data


@admin.register(Provider)
class ProviderAdmin(admin.ModelAdmin):
    form = ProviderForm
    list_display = ["name", "base_url", "enabled", "has_platform"]

    @admin.display(boolean=True)
    def has_platform(self, obj):
        return bool(obj.platform)


@admin.register(Model)
class ModelAdmin(admin.ModelAdmin):
    list_display = ["provider", "name", "enabled"]


@admin.register(Usage)
class UsageAdmin(admin.ModelAdmin):
    list_display = ["id", "user", "purpose", "sequence", "provider", "model", "source", "state", "tokens", "debit", "created"]
    list_filter = ["purpose", "source", "state"]
    exclude = ["checkpoint", "request_hash"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Limits)
