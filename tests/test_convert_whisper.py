import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
import convert_whisper  # noqa: E402


class WhisperNamesTest(unittest.TestCase):
    def test_hugging_face_names_become_mlx_names(self):
        name = convert_whisper.mlx_name
        self.assertEqual(name("model.encoder.layers.3.self_attn.q_proj.weight"), "encoder.blocks.3.attn.query.weight")
        self.assertEqual(name("model.decoder.layers.0.encoder_attn_layer_norm.bias"), "decoder.blocks.0.cross_attn_ln.bias")
        self.assertEqual(name("model.decoder.layers.31.fc2.weight"), "decoder.blocks.31.mlp2.weight")
        self.assertEqual(name("model.decoder.embed_positions.weight"), "decoder.positional_embedding")
        self.assertEqual(name("model.encoder.layer_norm.weight"), "encoder.ln_post.weight")
        self.assertIsNone(name("model.encoder.embed_positions.weight"))

    def test_config(self):
        hf = {"num_mel_bins": 128, "max_source_positions": 1500, "d_model": 1280, "encoder_attention_heads": 20,
              "encoder_layers": 32, "vocab_size": 51866, "max_target_positions": 448,
              "decoder_attention_heads": 20, "decoder_layers": 32}
        self.assertEqual(convert_whisper.config(hf)["n_text_layer"], 32)
        self.assertEqual(convert_whisper.config(hf)["model_type"], "whisper")


if __name__ == "__main__":
    unittest.main()
