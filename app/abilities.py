"""The built-in list of special things that each app can do when Swampnet starts it, and the tool it uses for them.

It follows the makers' own documentation at the start of 2027, and says only what holds for the command-line apps: a model that can make
images elsewhere may not be able to here. skills.py turns it into what one agent can do. An agent's owner can change that.

tool: what it is called, shown to the planners and the owner. how: told to the agent when a task needs it.
note: shown to the owner. unless: when it isn't counted on, see `usual` in skills.py.
Sources: code.claude.com/docs/en/tools-reference, antigravity.google/docs/sdk/tools and agy's changelog (1.6.1 for PDFs, video and audio),
learn.chatgpt.com/docs/image-generation, /docs/pricing and /docs/config-file/config-basic.
"""
SEE = {"what": "read images"}

ABILITIES = {
    # Claude Code has no tool that makes images. In a run without auto mode it may not search either, because nobody is there to allow it.
    "claude": [
        {"what": "search the web", "unless": "edits only", "note": "Only where agents may run ordinary commands, or where you paste."},
        SEE, {"what": "read PDFs"}],
    # Antigravity, also with a Claude or GPT model in it
    "gemini": [
        {"what": "make images", "tool": "Nano Banana", "note": "Nano Banana also changes existing images. It makes JPEGs of about 1 megapixel and uses your Antigravity limits.",
         "how": "Use Nano Banana: your generate_image tool, or your image-generator helper if you don't have that tool yourself. It can also change an image that exists. "
                "Make the image with that tool. A picture or a link from the web doesn't count, and neither does one that you draw with code. "
                "It saves a JPEG of about 1 megapixel in a folder of its own, outside the project."},
        {"what": "search the web"}, SEE, {"what": "read PDFs"},
        {"what": "watch videos", "unless": "other model"}, {"what": "listen to audio", "unless": "other model"}],
    # Codex. Its web search reads OpenAI's own copy of the web unless its owner has set it to live.
    "gpt": [
        {"what": "make images", "tool": "GPT Image", "unless": "no paid plan",
         "note": "Codex makes images with GPT Image on paid ChatGPT plans, not on Free. Swampnet ticks it once Codex has reported a paid plan.",
         "how": "Use your built-in image_gen tool (the imagegen skill). Don't use a script with an API key instead, because that costs extra. It saves the image in a folder of its own, outside the project."},
        {"what": "search the web"}, SEE],
}


def entry(family, what):
    return next((x for x in ABILITIES.get(family, ()) if x["what"].lower() == what.lower()), {})
