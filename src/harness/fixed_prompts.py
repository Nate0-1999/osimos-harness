"""Format the same fixed instructions for model requests and Settings previews."""


def approved_actions(folders, walls):
    if not folders and not walls:
        return None
    lines = ["The owner allowed on a boundary card:"]
    if folders:
        lines.append(
            "writes in " + ", ".join(str(folder) for folder in folders) + " — write or edit those "
            "files by their full path from where you are; do not move there."
        )
    if "remote" in walls:
        lines.append("remote commands (network and git push) for this thread or request.")
    if "credentials" in walls:
        lines.append("reading credential files for this thread or request.")
    return " ".join(lines)


def oversized_result(kind, size, share, percent, limit, excerpt, *, journaled):
    return (
        f"Not delivered for its size: this {kind} is {size} tokens; its share is "
        f"{share} tokens ({percent}% of the {limit}-token compaction limit)."
        + (" The full text is in the conversation journal." if journaled else "")
        + f"\nHead:\n{excerpt}\n[the rest was not delivered for its size]"
    )


def worker_workspace(directory, components):
    return directory + "\n\n" + components


def worker_context(workspace, memory, clarifications):
    return "\n\n".join((workspace, memory, "Conductor clarifications:\n" + clarifications))


def native_message(history, memory, prompt):
    blocks = [f"{'User' if user else 'Assistant'}: {content}" for user, content in history]
    if memory:
        blocks.append(memory)
    blocks.append(prompt)
    return "\n\n".join(blocks)
