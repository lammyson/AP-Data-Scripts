# AP Data Scripts

Some scripts to help me learn python. Used to look at Archipelago data

Click on the links to go to a detailed description of that script
- [`get_room_data.py`](#get_room_datapy) - Gets data for an Archipelago room and stores to json  
- [`create_hint_graph.py`](#create_hint_graphpy) - Creates a hint graph from room data. Has a good number of options to show the data in different ways
  - Disclaimers
    - Hint chains can be misleading since it depends on players hinting in the first place
    - Loops can artificially inflate the number of nodes
- [`create_goal_data.py`](#create_goal_datapy) - Creates goal data json file from room data. Only supports some games
- [`parse_server_file.py`](#parse_server_filepy) - Parses a `.archipelago` server file and prints some info from it
- [`add_random_priority_locations.py`](#add_random_priority_locationspy) - Modifies a player yaml to do something like `priority_locations: random`

Run each python script with the `-h` or `--help` argument to see what you can do
```bash
python get_room_data.py -h
# A bunch of text will follow here detailing the arguments the script accepts
```

Typical order of how to run scripts
```mermaid
flowchart TD;
   A["get_room_data.py (at least once, and as-needed afterwards)"];
   B[create_hint_graph.py];
   C[create_goal_data.py];
   D[parse_server_file.py];
   E[add_random_priority_locations.py];
   A --> B;
   A --> C;
```

# Setup

### First time setup
```bash
# Install python 3.13 or below (unsure what the lowest version of python is supported)

# Clone this repository with submodules (you can use whatever git/github client you want to do this)
git clone https://github.com/lammyson/AP-Data-Scripts.git --recurse-submodules

# Note: This may not be needed anymore. Leaving this here just in case it's needed
#
# Linux only. Look up your specific package manager if you don't use apt
# sudo apt install build-essential graphviz libgraphviz-dev libgvplugin-neato-layout-dev libgvplugin-gd-dev libgvplugin-pango-dev

# Create a python virtual environment
python -m venv .venv

# Start the virtual environment
source .venv/bin/activate # bash
.\.venv\Scripts\Activate.ps1 # powershell

# Upgrade pip
pip install --upgrade pip

# Install python dependencies
pip install -r requirements.txt
```

### Every time you open a new terminal after the first time setup is complete
```bash
source .venv/bin/activate # bash
.\.venv\Scripts\Activate.ps1 # powershell
```

# Scripts
TODO - Generate a personal async and get some examples. Mainly want screenshots of the hint graphs (full graph and a single hint chain)

## [`get_room_data.py`](get_room_data.py)
Downloads data from an Archipelago webhost that implements the [Webhost API](https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/webhost%20api.md). Required by some of the scripts below

## [`create_hint_graph.py`](create_hint_graph.py)
Creates a hint graph of a room's hints. Graphs unfound progression hints from non-goaled slots by default. Can produce the following types of graphs:
- Create a graph of all the room's hints
- Create a subgraph of the room's hints centered around a certain slot and going up to a certain depth in either or both directions
- Create a hint chain. See [`examples/hint-graph-config.yaml`](examples/hint-graph-config.yaml) for more details

### Disclaimers
- Hint chains can be misleading since it depends on players hinting in the first place
- Loops can artificially inflate the number of nodes shown in a hint chain

Depends on [`get_room_data.py`](#get_room_datapy)

## [`create_goal_data.py`](create_goal_data.py)
Outputs goal data in a more human readable format. Only supports a few games

Depends on [`get_room_data.py`](#get_room_datapy)

## [`parse_server_file.py`](parse_server_file.py)
Parses the `*.archipelago` file that's part of a multiworld generation's output and outputs a bunch of data from that file

Example output:
```bash
python parse_server_file.py -f AP_33737960779764122074.zip --output-csv-all
Loaded file=AP_33737960779764122074.archipelago inside archive=AP_33737960779764122074.zip

Quick summary:
        Generated on version 0.6.8
        Number of players=13
        Number of locations=9071
        Number of spheres=15
        Number of start_inventory=102
        Number of start_hints=70

Wrote summary table to AP_33737960779764122074_summary.csv
Wrote detailed start hints table to AP_33737960779764122074_start_hints.csv
Wrote detailed start inventory table to AP_33737960779764122074_start_inventory.csv
Wrote spheres summary table to AP_33737960779764122074_spheres_summary.csv
Wrote detailed spheres table to AP_33737960779764122074_spheres_detailed.csv
```

## [`add_random_priority_locations.py`](add_random_priority_locations.py)
Modifies a player yaml to add a random amount of priority locations. Adds a block like the following to the end of the yaml file
```yaml
  "add_location_1":
    true: 1
    false: 1
  "add_location_2":
    true: 1
    false: 1
...
  triggers:
    - option_category: "<game>"
      option_name: "add_location_1"
      option_result: true
      options:
        "<game>":
          +priority_locations:
            - "location_1"
    - option_category: "<game>"
      option_name: "add_location_2"
      option_result: true
      options:
        "<game>":
          +priority_locations:
            - "location_2"
...
```

# Credits
- [Archipelago](https://archipelago.gg) - [source](https://github.com/ArchipelagoMW/Archipelago)
- [beautifulsoup](https://pypi.org/project/beautifulsoup4)
- [httpx2](https://pypi.org/project/httpx2)
- [jsonschema](https://pypi.org/project/jsonschema)
- [orjson](https://pypi.org/project/orjson)
- [pygraphviz](https://pypi.org/project/pygraphviz)
- [pyyaml](https://pypi.org/project/PyYAML)
- [tabulate](https://pypi.org/project/tabulate)
