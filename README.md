# Manimbot - AI-Powered Manim Animation Generator

Generate beautiful Manim animations using AI. Describe what you want to animate, and the system generates the code and renders it.

## Demo

![Demo](demo.gif)

### Current state with Integrals
![Demo2](Integral.gif)

## Architecture

![Diagram](./ARCHITECTURE_MERMAID.svg)

## Quick Start (30 Seconds)

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Set Up API Key
```bash
cp .env.example .env
# Choose one configuration below and remove unused example values
```

### 3. Run
```bash
python main.py
```

### 4. Describe Your Animation
```
Your request: a blue circle growing and rotating
```

Done! Your animation renders automatically.

## Detailed Setup Guide


### Prerequisites

Make sure you have:
- Python 3.10+
- Manim installed and working
- FFmpeg (for video rendering)

### Step-by-Step Setup

#### 1. Clone/Download the Project
```bash
cd ManimAiGen
```

#### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

#### 3. Choose one model server

Put one configuration in `.env` or export the variables in your shell. Uncomment only the lines for your chosen server. The selected server receives the animation brief, planning context and any code or render errors sent for repair.

- **Existing Together installations** only need `TOGETHER_API_KEY`. The default is [`moonshotai/Kimi-K3`](https://docs.together.ai/docs/serverless-models) with [reasoning disabled](https://docs.together.ai/docs/inference/chat/reasoning) to keep the output budget available for the answer. A Together key takes precedence over an unrelated OpenAI key when no provider is selected.
- **OpenAI** uses `OPENAI_API_KEY` and defaults to `gpt-4.1` when no Together key is set. Set `MANIMBOT_PROVIDER=openai` to choose it explicitly. The SDK reads `OPENAI_ORG_ID` and `OPENAI_PROJECT_ID` only for requests to OpenAI.
- **Azure OpenAI** uses `MANIMBOT_PROVIDER=azure`, `AZURE_OPENAI_API_KEY`, `MANIMBOT_BASE_URL=https://YOUR-RESOURCE.openai.azure.com/openai/v1/` and the deployment name as `MANIMBOT_MODEL`. This uses the v1 API.

For a local vLLM server, use the model ID it serves. A loopback server that accepts unauthenticated requests needs no key.

```dotenv
MANIMBOT_PROVIDER=compatible
MANIMBOT_BASE_URL=http://127.0.0.1:8000/v1
MANIMBOT_MODEL=local-model
```

A hosted Chat Completions server needs an HTTPS base URL including its API prefix, its own `MANIMBOT_API_KEY` and the exact model ID. Change or remove the key when switching servers. Do not include `/chat/completions` in the base URL. Remove the custom settings to switch back.

Choose a model that accepts `temperature`, `top_p` and `max_tokens`. Optional `MANIMBOT_TEMPERATURE` defaults to 0.7. Set a positive `MANIMBOT_MAX_TOKENS` to override output size for all stages. Zero or unset preserves the planner and code generator defaults. The planner does not retry timeouts or transient failures. It makes one plain-text fallback request if a 400 or 422 identifies JSON mode as the problem. Code generation and debugging allow up to two SDK retries. After an ambiguous timeout these can incur additional charges.

To check the request formats without calling a provider or rendering a scene, run `python -m unittest discover -s tests`.

## Usage

### Basic Usage

```bash
python main.py
```

Then enter your animation description when prompted:

```
Your request: a blue circle that grows larger and rotates 360 degrees while changing to red
```

### Output

Generated scenes are saved in the `generated_scenes/` directory with the scene class name as the filename.

## Examples

### Example 1: Simple Shape Animation
```
Request: Create a green square that morphs into a purple circle with a smooth animation
```

### Example 2: Mathematical Visualization
```
Request: Visualize a sine wave with animated points moving along the curve
```

### Example 3: Multiple Objects
```
Request: Show three bouncing balls of different colors interacting with each other
```

## Tips for Better Results

1. **Be Specific**: Describe exact movements, colors, and timing
2. **Use Examples**: The system learns from examples when generating code
3. **Start Simple**: Test with basic animations first
4. **Review Code**: Check generated code in `generated_scenes/` directory
5. **Iterate**: Refine your requests based on results

## Generating Higher Quality Videos

After testing with low quality, you can render in high quality:

1. Find your generated scene in `generated_scenes/`
2. Render with higher quality:

```bash
manim -qh generated_scenes/your_scene.py YourSceneClassName
```

## Troubleshooting

### API Key Error

Check the selected provider and its key variable. A custom server never inherits the OpenAI or Together key. No provider fallback occurs on authentication failure.

### Manim Not Found
```
Error: Manim rendering failed
```
**Solution:** Install Manim and verify it works: `manim --version`

### Rendering Timeout
**Solution:** The scene may be too complex. Simplify or render at a lower quality

### Memory Issues
**Solution:** Reduce quality level or break complex animations into multiple scenes

## Next Steps

- Explore the `examples/` directory for animation patterns
- Modify generated code to fine-tune results
- Create complex animations by combining multiple scenes
- Build animations in the `examples/` directory for training context

## License

MIT

## Support

For issues with:
- **Manim**: [Manim Documentation](https://docs.manim.community/)
- **TogetherAI**: [Together AI Support](https://together.ai/)
- **This Project**: Check the README or create an issue
