# Custom "Jarvis" wake word: Colab steps (O43)

- **For:** Rohit, whenever convenient. It doesn't block the voice loop, which uses openWakeWord's pretrained "hey jarvis" for now (D55).
- **Why Colab:** openWakeWord's automatic training uses Piper to generate synthetic speech and is only supported on Linux (D20). Colab runs it under your Google account on synthetic speech only, so no personal data is involved.
- **Source:** openWakeWord's `notebooks/automatic_model_training.ipynb` and `examples/custom_model.yml` (main branch, read 2026-12-02). The README also links a "simple" Colab notebook. I couldn't read that one (it needs a sign-in), so these steps use the detailed notebook, whose settings I could check.

## Steps

1. **Open the notebook in Colab:**
   https://colab.research.google.com/github/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb
2. **Use a GPU:** Runtime → Change runtime type → T4 GPU.
3. **Run the setup cells** as they are. They install the dependencies, clone `piper-sample-generator`, and download the room impulse responses, background audio, the ACAV100M negative features and the validation features.
4. **In the config cell, set these values.** The notebook loads `custom_model.yml` and then overrides some of its keys; replace its "hey sebastian" example values with these:

   ```python
   config["target_phrase"] = ["jarvis"]
   config["model_name"] = "jarvis"
   config["n_samples"] = 20000  # the yaml's recommended minimum (the notebook's demo uses 1,000)
   config["n_samples_val"] = 2000
   config["steps"] = 50000  # the yaml's default; the demo uses 10,000
   config["target_false_positives_per_hour"] = 0.2
   config["custom_negative_phrases"] = [
       "travis",
       "jervis",
       "nervous",
       "service",
       "harvest",
       "jars",
       "marvellous",
       "hey jarvis",
   ]
   ```

   - **Why "hey jarvis" is a negative:** the single word should fire on its own. Leave it out if you'd rather "hey jarvis" also triggers it; tell me which you chose.
   - **Leave the notebook's other values as they are:** `background_paths`, `feature_data_files`, `false_positive_validation_data_path`, `target_accuracy` and `target_recall`.
5. **Run the three training steps:** generate clips, augment, train.
   - **Time:** the notebook's demo (1,000 samples) generates its clips in about 10 minutes. At 20,000 samples, expect a few hours in total.
   - **Disconnects:** free Colab can disconnect long runs. If yours does, rerun with `n_samples = 10000`, and tell me so I can note it.
6. **Download** `my_custom_model/jarvis.onnx` from the file pane. The `.tflite` isn't needed; the Core runs ONNX on Windows (D20).
7. **Send it to me.** Put it anywhere and tell me the path. I'll then:
   - copy it to `%JARVIS_DATA_DIR%\models\wakeword\jarvis.onnx` and record its sha256;
   - measure it against the pretrained "hey jarvis" on your own audio:
     - false rejects: 50 "Jarvis" utterances through the glasses and the desk mic;
     - false accepts per hour: an hour or more of ordinary room audio with the TV and talk on;
   - pick the threshold from those numbers (openWakeWord's own target is under 5% false rejects and under 0.5 false accepts per hour);
   - swap it in through the `WakeWord` setting, and tick the STATUS item with the report as evidence.

## Risks

- **A single short word is harder than a phrase.** It gives fewer phonemes to match, so expect more false accepts. If the custom model can't reach the target, the numbers go to you as a decision: keep "hey jarvis", or retrain with more samples.
- **Synthetic voices only:** the model may miss your accent through the glasses' narrowband microphone. The false-reject test above uses your real voice for exactly this reason.
