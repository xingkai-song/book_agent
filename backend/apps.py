from django.apps import AppConfig


class BackendConfig(AppConfig):
    name = "backend"
    # 保留已有迁移记录、表名、内容类型与权限所使用的应用标识。
    label = "shuban"
    verbose_name = "书伴"
