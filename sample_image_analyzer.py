#!/usr/bin/env python3

import argparse
import json
import os
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
import torch
from PIL import Image
from transformers import AutoProcessor, BitsAndBytesConfig, Qwen3VLForConditionalGeneration
from urllib.parse import unquote, urlparse


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_MODEL_PATH = Path(
    os.getenv("IMAGE_READ_MODEL_PATH")
    or os.getenv("VIDEO_READ_MODEL_PATH")
    or (ROOT_DIR / "models" / "qwen3-vl-4b")
)
DEFAULT_SAMPLE_FILE = ROOT_DIR / "sample_image.txt"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "outputs"
DEFAULT_MAX_IMAGE_EDGE = int(os.getenv("IMAGE_READ_MAX_IMAGE_EDGE") or "2560")


def load_prompt(prompt_path: Path) -> str:
    return prompt_path.read_text(encoding="utf-8").strip()


def load_sample_data(sample_file: Path) -> list[dict[str, Any]]:
    return json.loads(sample_file.read_text(encoding="utf-8"))


def select_media_sources(sample_data: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, str]]:
    selected: list[dict[str, str]] = []

    for group in sample_data:
        for media in group.get("files", []):
            media_kind = media.get("mediaKind")
            if media_kind == "photo":
                image_url = media.get("r2Url")
                source_field = "r2Url"
            elif media_kind == "video":
                image_url = media.get("posterUrl")
                source_field = "posterUrl"
            else:
                continue

            if not image_url:
                continue

            selected.append(
                {
                    "group_key": group.get("groupKey", ""),
                    "file_id": media.get("id", ""),
                    "media_kind": media_kind,
                    "image_url": image_url,
                    "source_field": source_field,
                }
            )

            if limit is not None and len(selected) >= limit:
                return selected

    return selected


def strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


def resize_image_for_inference(image: Image.Image, max_edge: int = DEFAULT_MAX_IMAGE_EDGE) -> Image.Image:
    width, height = image.size
    longest_edge = max(width, height)
    if longest_edge <= max_edge:
        return image

    scale = max_edge / longest_edge
    resized_size = (
        max(1, round(width * scale)),
        max(1, round(height * scale)),
    )
    return image.resize(resized_size, Image.Resampling.LANCZOS)


def download_image(image_url: str, timeout: int = 60) -> Image.Image:
    if urlparse(image_url).scheme == "file":
        image = Image.open(Path(unquote(urlparse(image_url).path)))
    else:
        response = requests.get(
            image_url,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
        image = Image.open(BytesIO(response.content))
    return resize_image_for_inference(image.convert("RGB"))


def load_model(model_path: Path) -> tuple[Qwen3VLForConditionalGeneration, AutoProcessor]:
    torch_dtype = torch.float16 if torch.cuda.is_available() else torch.float32
    cuda_available = torch.cuda.is_available()
    # device_map={"": 0} is required for quantized loading on transformers 5.x:
    # "auto" plans placements by quantized size but materializes weights at full
    # precision, which OOMs on an 8GB GPU.
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        str(model_path),
        torch_dtype=torch_dtype,
        device_map={"": 0} if cuda_available else "auto",
        quantization_config=(
            BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch_dtype,
            )
            if cuda_available
            else None
        ),
    )
    processor = AutoProcessor.from_pretrained(str(model_path))
    if hasattr(model, "generation_config"):
        model.generation_config.do_sample = False
        if hasattr(model.generation_config, "temperature"):
            model.generation_config.temperature = None
        if hasattr(model.generation_config, "top_p"):
            model.generation_config.top_p = None
    return model, processor


def _cleanup_inference_state(state: dict[str, Any]) -> None:
    while state:
        _, value = state.popitem()
        del value


def run_inference(
    model: Qwen3VLForConditionalGeneration,
    processor: AutoProcessor,
    image: Image.Image,
    prompt: str,
) -> str:
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": "input_image"},
                {"type": "text", "text": prompt},
            ],
        }
    ]

    state: dict[str, Any] = {}
    try:
        chat_text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        state["inputs"] = processor(text=[chat_text], images=[image], return_tensors="pt").to(model.device)

        with torch.no_grad():
            state["generated_ids"] = model.generate(
                **state["inputs"],
                max_new_tokens=512,
                do_sample=False,
            )

        state["trimmed_ids"] = [
            output_ids[len(input_ids) :]
            for input_ids, output_ids in zip(state["inputs"].input_ids, state["generated_ids"])
        ]
        return processor.batch_decode(state["trimmed_ids"], skip_special_tokens=True)[0]
    finally:
        _cleanup_inference_state(state)


def analyze_samples(
    model_path: Path,
    prompt_text: str,
    sample_file: Path,
    output_dir: Path,
    limit: int,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)

    sample_data = load_sample_data(sample_file)
    selected_media = select_media_sources(sample_data, limit=limit)

    model_start = time.time()
    model, processor = load_model(model_path)
    model_load_seconds = time.time() - model_start

    results: list[dict[str, Any]] = []
    for index, media in enumerate(selected_media, start=1):
        image = download_image(media["image_url"])
        infer_start = time.time()
        raw_response = run_inference(model, processor, image, prompt_text)
        inference_seconds = time.time() - infer_start

        result = {
            "index": index,
            **media,
            "image_size": {"width": image.width, "height": image.height},
            "inference_seconds": round(inference_seconds, 3),
            "result_text": raw_response,
        }
        results.append(result)
        print(
            f"[{index}/{len(selected_media)}] {media['media_kind']} "
            f"{media['file_id']} finished in {inference_seconds:.2f}s"
        )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = output_dir / f"sample_image_face_analysis_{timestamp}.json"
    payload = {
        "timestamp": timestamp,
        "model_path": str(model_path),
        "sample_file": str(sample_file),
        "sample_count": len(selected_media),
        "model_load_seconds": round(model_load_seconds, 3),
        "results": results,
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Analyze sample_image.txt media with Qwen3-VL-4B and a structured prompt."
    )
    parser.add_argument("--model-path", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--sample-file", type=Path, default=DEFAULT_SAMPLE_FILE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--prompt", required=True)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    output_path = analyze_samples(
        model_path=args.model_path,
        prompt_text=args.prompt,
        sample_file=args.sample_file,
        output_dir=args.output_dir,
        limit=args.limit,
    )
    print(f"Saved results to: {output_path}")


if __name__ == "__main__":
    main()
