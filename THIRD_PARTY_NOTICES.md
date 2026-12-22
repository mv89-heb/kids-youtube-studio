# Third-party model and runtime notices

This project downloads selected model assets at runtime. The repository does not include or redistribute their weights.

## Piper Hebrew Noa voice model

- Model: [thewh1teagle/piper-he-noa](https://huggingface.co/thewh1teagle/piper-he-noa)
- Model license: CC BY 4.0
- Attribution: Hebrew voice model "Noa" by thewh1teagle.
- License text: https://creativecommons.org/licenses/by/4.0/
- Attribution line for published descriptions:
  `Hebrew narration voice: Noa by thewh1teagle (CC BY 4.0). Model: https://huggingface.co/thewh1teagle/piper-he-noa | License: https://creativecommons.org/licenses/by/4.0/`

The model is used only when `KAGGLE_TTS_PROVIDER=piper-he-noa`. The Kaggle GitHub Actions workflow installs the Piper runtime into its ephemeral runner. Piper is intentionally excluded from the Render Docker image.

## Piper TTS runtime

- Runtime: [OHF-Voice/piper1-gpl](https://github.com/OHF-Voice/piper1-gpl)
- License: GPL-3.0-or-later
- The runtime is installed only in the ephemeral GitHub Actions runner for the Kaggle generation workflow; it is not included in the Render image or shipped to end users.
- Any future decision to bundle or distribute Piper with the application requires a separate GPL compliance review and source-distribution plan.

## CogVideoX-2B

- Model: [zai-org/CogVideoX-2b](https://huggingface.co/zai-org/CogVideoX-2b)
- Model license: Apache 2.0
- Downloaded by the Kaggle kernel at runtime; weights are not committed to this repository.

## LTX-Video 0.9.5

- Model: [Lightricks/LTX-Video-0.9.5](https://huggingface.co/Lightricks/LTX-Video-0.9.5)
- License: Open RAIL-M for the exact 2B 0.9.5 checkpoint.
- The license allows commercial use subject to its use-based restrictions. It also requires an intelligible disclosure when distributing machine-generated content. The default episode description includes an AI-generation disclosure.
- License file: https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.5.license.txt
- Do not publish generated episodes until the owner has reviewed the restrictions and completed the content-rights manifest.

## Publication gate

The project keeps `AUTO_PUBLISH_ENABLED=false` and the initial content-rights manifest blocks upload. These notices do not constitute owner approval of any asset or model for public/commercial publication.
