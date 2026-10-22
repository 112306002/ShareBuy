from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView


urlpatterns = [
    path("api/", include("api.urls")),
    path("api/payments/", include("payments.urls")),
    path('', include('api.urls')),
]

if settings.DEBUG:
    # Django 內建後台和內建的 JWT 登入（都是用 Django superuser 帳號）只給本機開發用：
    # 平台端是前端的 /admin/*、登入走 platform/login，跟這些無關。
    # 正式環境開著只會變成機器人掃描、嘗試登入的入口
    urlpatterns[:0] = [
        path("admin/", admin.site.urls),
        path("api/auth/login/", TokenObtainPairView.as_view(), name="token_login"),
        path("api/auth/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    ]
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
