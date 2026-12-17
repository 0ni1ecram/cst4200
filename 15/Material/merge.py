import json
from pathlib import Path
import uuid

input_files = [
    "Week_2 Session_2/Summary.ipynb",
    "Week_3 Session_1/sUMMARY.ipynb",
    "Week_4 Session_1/Summary.ipynb",
    "Week_4 Session_2/Summary.ipynb",
    "Week_5 Session_2/Summary.ipynb",
    "Week_6 Session_1/Summary.ipynb",
    "Week_6 Session_2/Summary.ipynb",
    "Week_7 Session_1/Untitled.ipynb",
    "Week_7 Session_2/Summary.ipynb",
    "Week_8 Session_1/Summary-4215-08_1.ipynb",
    "Week_8 Session_2/Summary_4215-08_2.ipynb",
    "Week_9 Session_1/Summary-4215_9-1.ipynb",
    "Week_9 Session_2/Summary.md",
    "Week_10 Session_1/Summary.ipynb",
    "Week_12 Session_1/Summary.ipynb",
    "Week_13 Session_1/Untitled.ipynb",
]

output_file = "master_notebook.ipynb"

master_nb = {
    "cells": [
        {
            "cell_type": "markdown",
            "id": str(uuid.uuid4()),
            "metadata": {},
            "source": [
                "# Master Data Science & AI Construction Analytics Notebook\n",
                "\n",
                (
                    "This master notebook combines all modules into a single"
                    " unified `.ipynb` file.\n"
                ),
                "---\n",
            ],
        }
    ],
    "metadata": {
        "kernelspec": {
            "display_name": "Python 3 (ipykernel)",
            "language": "python",
            "name": "python3",
        },
        "language_info": {
            "codemirror_mode": {"name": "ipython", "version": 3},
            "file_extension": ".py",
            "mimetype": "text/x-python",
            "name": "python",
            "nbconvert_exporter": "python",
            "pygments_lexer": "ipython3",
            "version": "3.10",
        },
    },
    "nbformat": 4,
    "nbformat_minor": 5,
}

for file_path in input_files:
  path = Path(file_path)
  if not path.exists():
    print(f"Skipping missing file: {file_path}")
    continue

  # Add a clear Markdown section divider for each merged file
  section_title = (
      f"{path.parent.name} - {path.stem}" if path.parent.name else path.stem
  )
  master_nb["cells"].append({
      "cell_type": "markdown",
      "id": str(uuid.uuid4()),
      "metadata": {},
      "source": [f"\n---\n# Section: {section_title}\n---\n"],
  })

  # Handle Markdown files (.md) as a single Markdown cell
  if path.suffix.lower() == ".md":
    with path.open("r", encoding="utf-8") as f:
      lines = f.readlines()
    master_nb["cells"].append({
        "cell_type": "markdown",
        "id": str(uuid.uuid4()),
        "metadata": {},
        "source": lines,
    })
    print(f"Merged Markdown file: {file_path}")
    continue

  # Handle Jupyter Notebook files (.ipynb)
  with path.open("r", encoding="utf-8") as f:
    nb = json.load(f)

  for cell in nb.get("cells", []):
    cell["id"] = str(uuid.uuid4())
    master_nb["cells"].append(cell)

  print(f"Merged {len(nb.get('cells', []))} cells from {file_path}")

with open(output_file, "w", encoding="utf-8") as f:
  json.dump(master_nb, f, indent=1, ensure_ascii=False)

print(
    f"\nSuccessfully created {output_file} with {len(master_nb['cells'])} total"
    " cells."
)