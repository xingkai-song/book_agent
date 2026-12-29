import uuid

from django.db import migrations, models


def keep_personal_settings(apps, schema_editor):
    keys = apps.get_model("shuban", "PersonalKey").objects.using(schema_editor.connection.alias)
    # 旧密钥可用于同一供应商的多个模型。保留密文和原地址，让本人填写模型 ID 后再启用。
    for key in keys.select_related("provider").iterator():
        keys.filter(pk=key.pk).update(base_url=key.provider.base_url, version=uuid.uuid4())


class Migration(migrations.Migration):
    dependencies = [("shuban", "0002_usage_purpose")]
    operations = [
        migrations.AddField("personalkey", "base_url", models.URLField(max_length=500, default=""),
                            preserve_default=False),
        migrations.AddField("personalkey", "model", models.CharField(max_length=200, default=""),
                            preserve_default=False),
        migrations.RunPython(keep_personal_settings),
        migrations.AlterUniqueTogether("personalkey", set()),
        migrations.RemoveField("personalkey", "provider"),
        migrations.RemoveField("provider", "allow_personal"),
        migrations.AlterField("personalkey", "version", models.UUIDField(default=uuid.uuid4, unique=True)),
        migrations.AlterField("turn", "model", models.ForeignKey(
            to="shuban.model", null=True, on_delete=models.PROTECT)),
        migrations.AlterField("turn", "model_version", models.UUIDField(null=True)),
        migrations.AlterField("turn", "provider_version", models.UUIDField(null=True)),
    ]
