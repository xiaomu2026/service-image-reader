import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from image_read import sample_image_analyzer
from image_read.sample_image_analyzer import (
    download_image,
    resize_image_for_inference,
    run_inference,
    select_media_sources,
)


class FakeInputs(dict):
    def __init__(self):
        super().__init__(input_ids=[[1, 2, 3]])
        self.input_ids = [[1, 2, 3]]
        self.to_calls = []

    def to(self, device):
        self.to_calls.append(device)
        return self


class FakeProcessor:
    def __init__(self, inputs):
        self.inputs = inputs

    def apply_chat_template(self, messages, tokenize, add_generation_prompt):
        return "chat text"

    def __call__(self, text, images, return_tensors):
        return self.inputs

    def batch_decode(self, trimmed_ids, skip_special_tokens):
        return ["decoded"]


class OOMModel:
    device = "cuda:0"

    def generate(self, **kwargs):
        raise RuntimeError("CUDA out of memory. Tried to allocate 1.00 MiB.")


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None


def build_image_bytes(size):
    image = Image.new("RGB", size, color="white")
    buffer = BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


class SampleImageAnalyzerTests(unittest.TestCase):
    def test_select_media_sources_prefers_photo_urls_and_video_posters(self):
        sample = [
            {
                "groupKey": "g1",
                "files": [
                    {
                        "id": "photo-1",
                        "mediaKind": "photo",
                        "r2Url": "https://example.com/photo-1.jpg",
                        "posterUrl": None,
                    },
                    {
                        "id": "video-1",
                        "mediaKind": "video",
                        "r2Url": "https://example.com/video-1.mp4",
                        "posterUrl": "https://example.com/video-1.poster.jpg",
                    },
                    {
                        "id": "video-2",
                        "mediaKind": "video",
                        "r2Url": "https://example.com/video-2.mp4",
                        "posterUrl": None,
                    },
                ],
            }
        ]

        selected = select_media_sources(sample)

        self.assertEqual(
            selected,
            [
                {
                    "group_key": "g1",
                    "file_id": "photo-1",
                    "media_kind": "photo",
                    "image_url": "https://example.com/photo-1.jpg",
                    "source_field": "r2Url",
                },
                {
                    "group_key": "g1",
                    "file_id": "video-1",
                    "media_kind": "video",
                    "image_url": "https://example.com/video-1.poster.jpg",
                    "source_field": "posterUrl",
                },
            ],
        )

    def test_download_image_downscales_only_oversized_images(self):
        large_image_bytes = build_image_bytes((3840, 2880))

        with patch(
            "image_read.sample_image_analyzer.requests.get",
            return_value=FakeResponse(large_image_bytes),
        ):
            image = download_image("https://example.com/large.jpg")

        self.assertEqual(image.size, (2560, 1920))

    def test_download_image_keeps_native_screenshot_resolution(self):
        screenshot_bytes = build_image_bytes((2560, 1440))

        with patch(
            "image_read.sample_image_analyzer.requests.get",
            return_value=FakeResponse(screenshot_bytes),
        ):
            image = download_image("https://example.com/screenshot.png")

        self.assertEqual(image.size, (2560, 1440))

    def test_download_image_keeps_smaller_images_unchanged(self):
        small_image_bytes = build_image_bytes((480, 640))

        with patch(
            "image_read.sample_image_analyzer.requests.get",
            return_value=FakeResponse(small_image_bytes),
        ):
            image = download_image("https://example.com/small.jpg")

        self.assertEqual(image.size, (480, 640))

    def test_download_image_loads_local_file_url_and_downscales(self):
        large_image_bytes = build_image_bytes((3840, 2880))
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "large.jpg"
            image_path.write_bytes(large_image_bytes)

            with patch("image_read.sample_image_analyzer.requests.get") as get_mock:
                image = download_image(image_path.as_uri())

        self.assertEqual(image.size, (2560, 1920))
        get_mock.assert_not_called()

    def test_resize_image_for_inference_does_not_upscale_smaller_images(self):
        image = Image.new("RGB", (270, 360), color="white")

        resized = resize_image_for_inference(image, max_edge=640)

        self.assertEqual(resized.size, (270, 360))

    def test_resize_image_for_inference_downscales_to_requested_edge(self):
        image = Image.new("RGB", (270, 360), color="white")

        resized = resize_image_for_inference(image, max_edge=320)

        self.assertEqual(resized.size, (240, 320))

    def test_run_inference_releases_request_scoped_tensors_on_error(self):
        inputs = FakeInputs()
        processor = FakeProcessor(inputs)
        cleanup_snapshots = []

        def cleanup_spy(state):
            cleanup_snapshots.append(list(state.keys()))
            state.clear()
            cleanup_snapshots.append(list(state.keys()))

        with patch(
            "image_read.sample_image_analyzer._cleanup_inference_state",
            side_effect=cleanup_spy,
            create=True,
        ) as cleanup_mock:
            with self.assertRaisesRegex(RuntimeError, "CUDA out of memory"):
                run_inference(OOMModel(), processor, object(), "prompt")

        self.assertEqual(inputs.to_calls, ["cuda:0"])
        self.assertEqual(cleanup_mock.call_count, 1)
        self.assertEqual(cleanup_snapshots, [["inputs"], []])


if __name__ == "__main__":
    unittest.main()
