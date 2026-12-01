from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken


class PublicAuthStaleCookieTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.cookies["access_token"] = "stale.invalid.jwt.token"
        self.user = User.objects.create_user(
            username="existinguser",
            email="existing@example.com",
            password="Password123!",
        )

    def test_health_check_ignores_stale_access_cookie(self):
        response = self.client.get("/api/auth/health/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_get_routes_ignores_stale_access_cookie(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_user_login_ignores_stale_access_cookie(self):
        response = self.client.post(
            "/api/auth/user/login/",
            {"username": "existinguser", "password": "Password123!"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access_token", response.cookies)

    def test_user_register_ignores_stale_access_cookie(self):
        response = self.client.post(
            "/api/auth/user/register/",
            {
                "username": "newuser",
                "email": "newuser@example.com",
                "password": "Password123!",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access_token", response.cookies)

    def test_token_refresh_ignores_stale_access_cookie(self):
        refresh = RefreshToken.for_user(self.user)
        self.client.cookies["refresh_token"] = str(refresh)
        response = self.client.post("/api/auth/token/refresh/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access_token", response.cookies)

    def test_google_login_ignores_stale_access_cookie(self):
        # Missing id_token should return 400 (from google_login), NOT 401
        missing_res = self.client.post("/api/auth/google/", {}, format="json")
        self.assertEqual(missing_res.status_code, status.HTTP_400_BAD_REQUEST)

        with patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "test-client-id"}), patch(
            "account.views.id_token.verify_oauth2_token",
            return_value={
                "email": "googleuser@example.com",
                "name": "Google User",
                "picture": "",
            },
        ):
            ok_res = self.client.post(
                "/api/auth/google/",
                {"id_token": "valid-google-id-token"},
                format="json",
            )

        self.assertEqual(ok_res.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_res.data["user"]["email"], "googleuser@example.com")
        self.assertIn("access_token", ok_res.cookies)
        self.assertIn("refresh_token", ok_res.cookies)
