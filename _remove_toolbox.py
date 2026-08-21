path = r'd:\qingting\huang\html\student_chat.html'
with open(path, 'r', encoding='utf-8') as f:
    lines = f.readlines()

start_marker = '//  减压工具箱'
end_marker = None
start_idx = None
end_idx = None

for i, line in enumerate(lines):
    if start_marker in line and start_idx is None:
        # Go back to include the comment separator line
        start_idx = i - 1  # the "// =====" line before
    if start_idx is not None and line.strip() == '}' and i > start_idx + 5:
        # Check if this is the end of maybeSuggestRelax (last function)
        # Look for maybeSuggestRelax a few lines before
        chunk = ''.join(lines[max(0,i-20):i+1])
        if 'maybeSuggestRelax' in chunk:
            end_idx = i + 1  # include this closing brace
            break

if start_idx is not None and end_idx is not None:
    print(f'Removing lines {start_idx+1} to {end_idx+1} ({end_idx-start_idx} lines)')
    new_lines = lines[:start_idx] + lines[end_idx:]
    with open(path, 'w', encoding='utf-8') as f:
        f.writelines(new_lines)
    print('Done')
else:
    print(f'Could not find boundaries: start={start_idx}, end={end_idx}')
    # Debug: show context around maybeSuggestRelax
    for i, line in enumerate(lines):
        if 'maybeSuggestRelax' in line:
            print(f'Line {i+1}: {line.rstrip()}')
