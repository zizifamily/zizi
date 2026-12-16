"""The Slovak Whisper for Zizi: python deploy/convert_whisper.py [OUT_DIR]

Downloads NaiveNeuron/whisper-large-v3-sk (MIT, a Slovak fine-tune of Whisper large-v3, in the
Hugging Face format) and writes it in the layout mlx_whisper loads: OUT_DIR/config.json and
OUT_DIR/weights.safetensors in float16 (default OUT_DIR: ZIZI_TOOLS/whisper/large-v3-sk, where
zizi_app.voice looks for it). Only renames and reshapes tensors; needs nothing beyond mlx and
huggingface_hub, which Zizi already has. Running it again when the model is there does nothing.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from zizi_core.paths import TOOLS  # noqa: E402

REPO = "NaiveNeuron/whisper-large-v3-sk"
OUT = TOOLS / "whisper" / "large-v3-sk"

_LAYER = re.compile(r"^model\.(encoder|decoder)\.layers\.(\d+)\.(.+)$")
_PARTS = {
    "self_attn.q_proj": "attn.query", "self_attn.k_proj": "attn.key", "self_attn.v_proj": "attn.value",
    "self_attn.out_proj": "attn.out", "self_attn_layer_norm": "attn_ln",
    "encoder_attn.q_proj": "cross_attn.query", "encoder_attn.k_proj": "cross_attn.key",
    "encoder_attn.v_proj": "cross_attn.value", "encoder_attn.out_proj": "cross_attn.out",
    "encoder_attn_layer_norm": "cross_attn_ln",
    "fc1": "mlp1", "fc2": "mlp2", "final_layer_norm": "mlp_ln",
}
_TOP = {
    "model.encoder.conv1": "encoder.conv1", "model.encoder.conv2": "encoder.conv2",
    "model.encoder.layer_norm": "encoder.ln_post", "model.decoder.layer_norm": "decoder.ln",
    "model.decoder.embed_tokens": "decoder.token_embedding",
}


def mlx_name(name: str) -> str | None:
    """The mlx_whisper name of a Hugging Face Whisper tensor; None for what mlx_whisper computes itself."""
    if name == "model.encoder.embed_positions.weight" or name == "proj_out.weight":
        return None                      # sinusoids; the output projection is the token embedding
    if name == "model.decoder.embed_positions.weight":
        return "decoder.positional_embedding"
    found = _LAYER.match(name)
    if found:
        side, index, rest = found.groups()
        module, _, kind = rest.rpartition(".")
        return f"{side}.blocks.{index}.{_PARTS[module]}.{kind}"
    module, _, kind = name.rpartition(".")
    return f"{_TOP[module]}.{kind}"


def config(hf: dict) -> dict:
    return {"n_mels": hf["num_mel_bins"], "n_audio_ctx": hf["max_source_positions"],
            "n_audio_state": hf["d_model"], "n_audio_head": hf["encoder_attention_heads"],
            "n_audio_layer": hf["encoder_layers"], "n_vocab": hf["vocab_size"],
            "n_text_ctx": hf["max_target_positions"], "n_text_state": hf["d_model"],
            "n_text_head": hf["decoder_attention_heads"], "n_text_layer": hf["decoder_layers"],
            "model_type": "whisper"}


def convert(source: Path, out: Path) -> None:
    import mlx.core as mx

    hf = json.loads((source / "config.json").read_text())
    weights = {}
    for shard in sorted(source.glob("*.safetensors")):
        for name, tensor in mx.load(str(shard)).items():
            target = mlx_name(name)
            if target is None:
                continue
            if target.endswith(("conv1.weight", "conv2.weight")):
                tensor = tensor.transpose(0, 2, 1)       # (out, in, k) → (out, k, in)
            weights[target] = tensor.astype(mx.float16)
    cfg = config(hf)
    half = cfg["n_text_layer"] // 2   # word timings: every head of the upper half, as mlx's converter does
    weights["alignment_heads"] = mx.array([[layer, head] for layer in range(half, cfg["n_text_layer"])
                                           for head in range(cfg["n_text_head"])], dtype=mx.int64)
    out.mkdir(parents=True, exist_ok=True)
    part = out / "weights.part.safetensors"   # mlx adds .safetensors to any other name
    mx.save_safetensors(str(part), weights)
    (out / "config.json").write_text(json.dumps(cfg, indent=4))
    part.rename(out / "weights.safetensors")


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    if (out / "weights.safetensors").exists():
        print("Slovak Whisper: already there")
        return
    from huggingface_hub import snapshot_download
    source = Path(snapshot_download(REPO, allow_patterns=["config.json", "*.safetensors"]))
    convert(source, out)
    print("Slovak Whisper:", out)


if __name__ == "__main__":
    main()
