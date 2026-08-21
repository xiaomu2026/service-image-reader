import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SYSTEMD_DIR = ROOT_DIR / "deploy" / "systemd"


class SystemdUnitTests(unittest.TestCase):
    def test_image_reader_api_unit_targets_service_image_reader_port_55010(self):
        unit_path = SYSTEMD_DIR / "image-reader-api.service"
        content = unit_path.read_text(encoding="utf-8")

        self.assertIn("Description=Image Reader FastAPI Service", content)
        self.assertIn("WorkingDirectory=%h/service-image-reader", content)
        self.assertIn("EnvironmentFile=-%h/service-image-reader/local.env", content)
        self.assertIn("Environment=PYTHONPATH=%h/service-image-reader", content)
        self.assertIn("Environment=PORT=55010", content)
        self.assertIn(
            "ExecStart=%h/service-image-reader/venv/bin/python %h/service-image-reader/scripts/run_api.py",
            content,
        )
        self.assertIn("WantedBy=default.target", content)

    def test_image_reader_api_unit_does_not_reference_legacy_runtime(self):
        unit_path = SYSTEMD_DIR / "image-reader-api.service"
        content = unit_path.read_text(encoding="utf-8")

        self.assertNotIn("/home/xiaomu/image_read", content)
        self.assertNotIn("image-read-api.service", content)

    def test_image_reader_cloudflare_tunnel_unit_uses_wrapper_and_user_level_paths(self):
        unit_path = SYSTEMD_DIR / "image-reader-cloudflare-tunnel.service"
        content = unit_path.read_text(encoding="utf-8")

        self.assertIn("Description=Image Reader Cloudflare Tunnel (service-image-reader.kukukala.com)", content)
        self.assertIn("After=network-online.target image-reader-api.service", content)
        self.assertIn("Wants=network-online.target image-reader-api.service", content)
        self.assertIn("WorkingDirectory=%h/service-image-reader", content)
        self.assertIn("EnvironmentFile=%h/service-image-reader/local.env", content)
        self.assertIn("ExecStartPre=/usr/bin/nm-online -q --timeout=30", content)
        self.assertIn("%h/.local/bin/run-cloudflared-main-route.sh tunnel --no-autoupdate --protocol http2 run", content)
        self.assertIn('--token "$CLOUDFLARE_TUNNEL_TOKEN"', content)
        self.assertNotIn("--dns-resolver-addrs 1.1.1.1:53", content)
        self.assertIn("WantedBy=default.target", content)

    def test_image_reader_cloudflare_tunnel_unit_does_not_reference_legacy_runtime(self):
        unit_path = SYSTEMD_DIR / "image-reader-cloudflare-tunnel.service"
        content = unit_path.read_text(encoding="utf-8")

        self.assertNotIn("/home/xiaomu/image_read", content)
        self.assertNotIn("image-read-cloudflared.service", content)


if __name__ == "__main__":
    unittest.main()
