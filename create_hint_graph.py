from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import enum
import io
from itertools import pairwise
import jsonschema
import orjson
from pathlib import Path
from PIL import Image
import pygraphviz
import time
from typing import Any, NamedTuple
import warnings
import yaml

from get_room_data import get_file_safe_name, RoomData, SlotMapping


script_dir = Path(__file__).resolve().parent

# TODO - Make this into a library
# - Function that takes the data from hints_processed.json and does all the display stuff
# So then we can make a python script that does
# - Process hints into hints_processed.json once
# - Call the hint graph creation function multiple times with different args depending on what we want


# TODO - put this in some common library file
def orjson_default(obj):
    """Passed to orjson.dumps to serialize NamedTuples into dicts"""
    if hasattr(obj, "_asdict"):
        return obj._asdict()
    return obj


def get_slot_ids_from_names(slot_names: list[str], slot_mapping: list[SlotMapping]) -> list[int]:
    """Get list of 1-based slot ids from a list of slot names"""
    if slot_names is None or slot_mapping is None:
        return []

    slot_ids: list[int] = []
    for slot_name in slot_names:
        matches = [player for player in slot_mapping if player.name == slot_name]

        if len(matches) == 0:
            raise KeyError(f"slot_name={slot_name} not found in slot_mapping.json. "
                           "Please check your spelling")
        elif len(matches) >= 2:
            raise KeyError(f"slot_name={slot_name} found multiple times. This should never happen. "
                           "Run get-room-info.py to pull fresh data")

        slot_ids.append(matches[0].id)

    return slot_ids


def get_slot_name_from_id(slot_id: int, slot_mapping: list[SlotMapping]) -> str:
    slot_name = slot_mapping[slot_id].name
    return slot_name


# https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/network%20protocol.md#hintstatus
class HintStatus(enum.IntEnum):
    HINT_UNSPECIFIED = 0   # The receiving player has not specified any status
    HINT_NO_PRIORITY = 10  # The receiving player has specified that the item is unneeded
    HINT_AVOID = 20        # The receiving player has specified that the item is detrimental
    HINT_PRIORITY = 30     # The receiving player has specified that the item is needed
    HINT_FOUND = 40        # The location has been collected. Status cannot be changed once found.


# https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/network%20protocol.md#hint
class Hint(NamedTuple):
    receiving_player: int
    finding_player: int
    location: int
    item: int
    found: bool
    entrance: str = ""
    item_flags: int = 0
    status: HintStatus = HintStatus.HINT_UNSPECIFIED


class HintProcessed(NamedTuple):
    """Internal hint type to make creating the hint graph easier"""
    id: int
    finding_player: int
    receiving_player: int
    location_name: str
    item_name: str
    found: bool
    entrance: str
    item_flags: int
    status: HintStatus
    sphere: int | None = None


@dataclass
class PlayerHints:
    """Internal hint type to make creating the hint graph easier"""
    player_num: int
    slot_name: str
    game: str
    alias: str | None
    has_goaled: bool
    has_hint: bool
    is_item_link: bool
    node_name: str
    hints_to_find: list[HintProcessed]
    hints_to_receive: list[HintProcessed]


class HintMode(enum.IntEnum):
    HINT_GRAPH_MODE = 0     # Show the full hint graph
    HINT_SUBGRAPH_MODE = 1  # Show a subgraph from the full hint graph
    HINT_CHAIN_MODE = 2     # Show a smaller set of a subgraph with only certain directions displayed


class CommonHintGraphOptions(NamedTuple):
    highlight_slots: list[str] = []
    show_entrances: bool = False
    show_found_hints: bool = False
    show_goaled_slots: bool = False
    merge_hints: bool = True


class HintGraphConfig(NamedTuple):
    class Direction(enum.StrEnum):
        FINDER = "finder"      # Same as child direction
        RECEIVER = "receiver"  # Same as parent direction

    class HintChainOptions(NamedTuple):
        hint_chain_slots: list[str]
        direction: HintGraphConfig.Direction
        search_last_slot: bool
        common_options: CommonHintGraphOptions = CommonHintGraphOptions()

    class HintSubgraphOptions(NamedTuple):
        hint_subgraph_slot: str
        finder_depth: int
        receiver_depth: int
        common_options: CommonHintGraphOptions = CommonHintGraphOptions()

    class HintGraphOptions(NamedTuple):
        common_options: CommonHintGraphOptions = CommonHintGraphOptions()

    hint_graph_options: dict[str, dict[str, list[HintChainOptions] | list[HintSubgraphOptions] | HintGraphOptions]]


def _validate_yaml(yaml_file: str, schema_file: str):
    with open(yaml_file, "r") as f:
        yaml_data = yaml.safe_load(f)
    with open(schema_file, "r") as f:
        schema_data = yaml.safe_load(f)
    try:
        jsonschema.validate(yaml_data, schema_data)
    except jsonschema.ValidationError as e:
        raise jsonschema.ValidationError(f"{e.message} at {e.absolute_path}")


class HintGrapher():
    _hint_ids_in_graph: list[int] = []

    def _add_hint(self, dot: pygraphviz.AGraph, hint: HintProcessed, merge_hints: bool, show_entrances: bool):
        """Add a hint to the given graph"""

        if merge_hints:
            label = f"{hint.item_name} at {hint.location_name}"
        else:
            label = f"{hint.item_name} at\n{hint.location_name}"

        if hint.entrance and show_entrances:
            label = f"{label}\n({hint.entrance})"

        if merge_hints:
            if dot.has_edge(hint.finding_player, hint.receiving_player):
                if hint.id not in self._hint_ids_in_graph:
                    self._hint_ids_in_graph.append(hint.id)
                    edge = dot.get_edge(hint.finding_player, hint.receiving_player)
                    edge.attr['label'] = f"{label}\n{edge.attr['label']}"  # pyright: ignore[reportAttributeAccessIssue]
            else:
                dot.add_edge(u=hint.finding_player, v=hint.receiving_player, label=label)
                self._hint_ids_in_graph.append(hint.id)
        else:
            dot.add_edge(u=hint.finding_player, v=hint.receiving_player, label=label)

    def _save_graph(self, dot: pygraphviz.AGraph, data_folder: str, output_filename: str, output_format: str, output_engine: str):
        # Save it!
        output_file: str = f"{data_folder}/graphs/{output_filename}.{output_format}"
        print(f"Number of players={dot.number_of_nodes()} | Number of hints={dot.number_of_edges()} | Saving to \"{output_file}\"")
        Path(f"{data_folder}/graphs/dot").mkdir(parents=True, exist_ok=True)
        dot.write(f"{data_folder}/graphs/dot/{output_filename}.dot")

        start_time = time.perf_counter()
        if output_format == "avif":
            jpg_data = dot.draw(format="jpg", prog=output_engine, args="-v")
            if jpg_data is None:
                raise RuntimeError("Unable to convert to an intermediate jpg when creating the avif file")
            with Image.open(io.BytesIO(jpg_data)) as image:
                image.save(output_file)
        # TODO - Configure png to save it smaller
        else:
            dot.draw(path=output_file, format=output_format, prog=output_engine, args="-v")
        end_time = time.perf_counter()

        execution_time = end_time - start_time
        print(f"Hint graph creation took {execution_time:.6f} seconds to run")

    def _set_node_name(self, slot_name: str, alias: str | None, is_item_link: bool) -> str:
        if alias:
            node_name = f"{alias}\n({slot_name})"
        elif is_item_link:
            node_name = f"item_link:\n{slot_name}"
        else:
            node_name = f"{slot_name}"
        return node_name

    def process_hints(
            self,
            data_folder: str | Path,
            tracker: dict,
            slot_mapping: list[SlotMapping],
            room_datapackages: dict) -> list[HintProcessed]:
        """
        Processes hints by removing duplicate hints between the finding and receiving players and performs the
        location and item name lookups
        """

        # Flatten all the tracker["hints"][idx]["hints"] into a single list of dicts while getting rid of dupes
        # Add 1 for the special Archipelago slot at slot 0
        # finding_player_count = [0] * (len(static_tracker["player_game"]) + len(static_tracker["groups"]) + 1)
        hints_seen: list[Hint] = []
        hints_unique: list[HintProcessed] = []
        hint_id: int = 0
        for player_hints in tracker["hints"]:
            for h in player_hints["hints"]:
                hint = Hint(*h)
                if hint not in hints_seen:
                    hints_seen.append(hint)

                    finding_player = [slot for slot in slot_mapping if hint.finding_player == slot.id][0]
                    receiving_player = [slot for slot in slot_mapping if hint.receiving_player == slot.id][0]

                    location = [location_name for location_name, location_id in room_datapackages[finding_player.game]["location_name_to_id"].items()
                                if location_id == hint.location]
                    item = [item_name for item_name, item_id in room_datapackages[receiving_player.game]["item_name_to_id"].items()
                            if item_id == hint.item]

                    if len(item) == 0:
                        print(f"Unable to find item={hint.item} for game {receiving_player.game} "
                              f"for player {receiving_player.name} with id={hint.receiving_player}")
                        item.append(f"Unknown item: {hint.item}")
                    if len(location) == 0:
                        print(f"Unable to find location={hint.location} for game {finding_player.game} "
                              f"for player {finding_player.name} with id={hint.finding_player}")
                        location.append(f"Unknown location: {hint.location}")

                    hints_unique.append(HintProcessed(
                        id=hint_id,
                        finding_player=hint.finding_player,
                        receiving_player=hint.receiving_player,
                        location_name=location[0],
                        item_name=item[0],
                        found=hint.found,
                        entrance=hint.entrance,
                        item_flags=hint.item_flags,
                        status=hint.status,
                        sphere=None
                    ))
                    hint_id += 1

        with open(f"{data_folder}/hints.json", "wb") as f:
            f.write(orjson.dumps(hints_unique, default=orjson_default))
        with open(f"{data_folder}/hints_last_processed.json", "wb") as f:
            f.write(orjson.dumps({"hints_last_processed": datetime.now(tz=timezone.utc)}))

        return hints_unique

    # TODO - Just take the data_folder as input?
    def filter_hints(
            self,
            hints: list[HintProcessed],
            tracker: dict,
            slot_mapping: list[SlotMapping],
            show_found_hints: bool = False,
            show_goaled_slots: bool = False) -> list[PlayerHints]:
        """Filters hints based on the configured inputs"""

        # Create the initial list of hints with
        hints_filtered: list[PlayerHints] = []

        # Add the special Archipelago slot (also makes indexing 0-based yay!)
        hints_filtered.append(PlayerHints(
            player_num=0,
            slot_name="Archipelago",
            game="Archipelago",
            alias=None,
            has_goaled=True,
            hints_to_find=[],
            hints_to_receive=[],
            has_hint=False,
            is_item_link=False,
            node_name="Archipelago"
        ))

        # Add the normal slots
        for idx, player in enumerate(slot_mapping):
            if len(player.item_link_members) == 0:
                hints_filtered.append(PlayerHints(
                    player_num=tracker["aliases"][idx]["player"],
                    slot_name=player.name,
                    game=player.game,
                    alias=tracker["aliases"][idx]["alias"],
                    has_goaled=tracker["player_status"][idx]["status"] == 30,
                    hints_to_find=[],
                    hints_to_receive=[],
                    has_hint=False,
                    is_item_link=False,
                    node_name=self._set_node_name(slot_name=player.name, alias=tracker["aliases"][idx]["alias"], is_item_link=False)
                ))
            else:
                hints_filtered.append(PlayerHints(
                    player_num=player.id,
                    slot_name=player.name,
                    game=player.game,
                    alias=None,
                    has_goaled=False,
                    hints_to_find=[],
                    hints_to_receive=[],
                    has_hint=False,
                    is_item_link=True,
                    node_name=self._set_node_name(slot_name=player.name, alias=None, is_item_link=True)
                ))

        # Add hints to hints_processed
        for hint in hints:
            # Skip hints that were found
            if not show_found_hints and hint.found:
                continue

            # TODO - Eventually make this configurable
            # Skip non-progression hints
            if hint.item_flags & 0x1 != 0x1:
                continue

            # Skip received hints from slots that are goaled
            if not show_goaled_slots and hints_filtered[hint.receiving_player].has_goaled:
                continue

            hints_filtered[hint.finding_player].hints_to_find.append(hint)
            hints_filtered[hint.receiving_player].hints_to_receive.append(hint)
            hints_filtered[hint.finding_player].has_hint = True
            hints_filtered[hint.receiving_player].has_hint = True

        return hints_filtered

    # def _parse_arguments(self):
    def _main(self):
        parser = argparse.ArgumentParser(
            description="Create a hint graph of a room's hints. "
            "Graphs all unfound progression hints from all non-goaled slots by default. "
            "Requires room data from get_room_data.py")
        parser.add_argument(
            "-f", "--data-folder",
            required=True,
            type=Path,
            metavar="FOLDER",
            help="(Required) Folder containing room data retrieved by get_room_data.py")
        parser.add_argument(
            "-hgc", "--hint-graph-config",
            required=True,
            type=Path,
            metavar="FILE",
            help="(Required) Hint graph config file. See `examples/hint-graph-config.yaml` for details")

        parser.add_argument(
            "-d", "--debug",
            default=False,
            action="store_true",
            help=argparse.SUPPRESS)
        parser.add_argument(
            "-v", "--verbose",
            default=False,
            action="store_true",
            help="Print more information")
        # parser.add_argument(
        #     "--show-entrances",
        #     default=False,
        #     action="store_true",
        #     help="Show entrance info in the hint graph. Warning: This can add a lot of bloat to the hint graph")
        # parser.add_argument(
        #     "--show-found-hints",
        #     default=False,
        #     action="store_true",
        #     help="Show found hints. Warning: This can add a lot of bloat to the hint graph")
        # parser.add_argument(
        #     "--show-goaled-slots",
        #     default=False,
        #     action="store_true",
        #     help="Show goaled slots")
        # parser.add_argument(
        #     "--no-merge-hints",
        #     default=False,
        #     action="store_true",
        #     help="Do not merge hints into a single edge. Default is to merge hints into a single edge")

        # # TODO - Rename parents/children to finder/receiver?
        # # Formal term is predecessor/successor
        # hint_subgraph_group = parser.add_argument_group(
        #     "Hint subgraph options. Shows all hints between all players in the subgraph (optional)")
        # hint_subgraph_group.add_argument(
        #     "--hint-subgraph-slot",
        #     metavar="SLOT",
        #     help="Slot name of the slot the hint subgraph will be centered around. "
        #     "Requires one of the --[child-|parent-]depth options")
        # hint_subgraph_group.add_argument(
        #     "--depth",
        #     metavar="DEPTH",
        #     type=int,
        #     help="Sets how deep in the hint subgraph to display in both directions. "
        #     "Requires the --hint-subgraph-slot option")
        # hint_subgraph_group.add_argument(
        #     "--child-depth",
        #     metavar="DEPTH",
        #     type=int,
        #     help="Sets how deep in the hint subgraph to display for slots that depend on you. "
        #     "Requires the --hint-subgraph-slot option. Overrides --depth option")
        # hint_subgraph_group.add_argument(
        #     "--parent-depth",
        #     metavar="DEPTH",
        #     type=int,
        #     help="Sets how deep in the hint subgraph to display for slots that you depend on. "
        #     "Requires the --hint-subgraph-slot option. Overrides --depth option")
        # hint_subgraph_group.add_argument(
        #     "-hs", "--highlight-slots",
        #     nargs="*",
        #     metavar="SLOT",
        #     help="(Optional) List of slot names to highlight in the hint (sub)graph")
        # # TODO - Provide an option for the hint subgraph to show in edges, out edges or both?

        # hint_chain_group = parser.add_argument_group(
        #     "Hint chain options. Shows hints in a single direction for all selected players (optional)")

        output_group = parser.add_argument_group("File output options (optional)")
        # output_group.add_argument(
        #     "-o", "--output-filename",
        #     metavar="FILE",
        #     help="Partial output filename for the graph. Only valid for non-hint chain graphs. "
        #     "Data fetch date and extension are appended. "
        #     "Example: <output-filename>_<fetch-date>.svg")
        output_group.add_argument(
            "--output-format",
            default="svg",
            choices=["svg", "jpg", "png", "avif"],
            help="Output file format. Default is svg")
        output_group.add_argument(
            "--output-engine",
            default="dot",
            choices=["dot", "circo"],
            help="Layout engine for graphviz to use when creating the hint graph. "
            "Default is dot")
        output_group.add_argument(
            "--graph-rankdir",
            default="LR",
            choices=["LR", "RL", "TB", "BT"],
            help="Graph layout direction. "
                 "LR (left to right), RL (right to left), TB (top to bottom), BT (bottom to top). "
                 "Default is LR.")

        args = parser.parse_args()
        debug: bool = args.debug
        verbose: bool = args.verbose

        if debug:
            print("Just after argument parsing")
            print("\tGeneral options:")
            print(f"\t\tdata-folder={args.data_folder}")
            # print(f"\t\tshow-entrances={args.show_entrances}")
            # print(f"\t\tshow-found-hints={args.show_found_hints}")
            # print(f"\t\tshow-goaled-slots={args.show_goaled_slots}")
            # print(f"\t\tno-merge-hints={args.no_merge_hints}")
            # print("\tHint subgraph options:")
            # print(f"\t\thint-subgraph-slot={args.hint_subgraph_slot}")
            # print(f"\t\tdepth={args.depth}")
            # print(f"\t\tchild-depth={args.child_depth}")
            # print(f"\t\tparent-depth={args.parent_depth}")
            # print(f"\t\thighlight-slots={args.highlight_slots}")
            # print("\tHint chain options:")
            print(f"\t\thint-graph-config={args.hint_graph_config}")
            print("\tOutput options:")
            # print(f"\t\toutput-filename={args.output_filename}")
            print(f"\t\toutput-format={args.output_format}")
            print(f"\t\toutput-engine={args.output_engine}")
            print(f"\t\tgraph-rankdir={args.graph_rankdir}")
            print("")

        # show_entrances: bool = args.show_entrances
        # show_found_hints: bool = args.show_found_hints
        # show_goaled_slots: bool = args.show_goaled_slots
        # merge_hints: bool = not args.no_merge_hints
        output_format = args.output_format
        output_engine = args.output_engine
        graph_rankdir = args.graph_rankdir

        if not args.data_folder.exists():
            parser.error(f"Data folder={args.data_folder} does not exist")
        if not Path(args.data_folder).is_dir():
            parser.error(f"Data folder={args.data_folder} is not a directory")

        # show_parent_nodes: bool = False
        # show_child_nodes: bool = False
        # parent_depth: int = 2147483647
        # child_depth: int = 2147483647

        # if args.depth:
        #     show_parent_nodes = True
        #     parent_depth = args.depth
        #     show_child_nodes = True
        #     child_depth = args.depth
        # if args.parent_depth:
        #     show_parent_nodes = True
        #     parent_depth = args.parent_depth
        # if args.child_depth:
        #     show_child_nodes = True
        #     child_depth = args.child_depth

        # depth_option_provided: bool = args.depth is not None or args.parent_depth is not None or args.child_depth is not None
        # hint_subgraph_slot_provided: bool = args.hint_subgraph_slot is not None
        # hint_subgraph_enabled: bool = depth_option_provided and hint_subgraph_slot_provided
        # if depth_option_provided and not hint_subgraph_slot_provided:
        #     parser.error("The --hint-subgraph-slot argument is required when using --depth|--child-depth|--parent-depth")
        # if hint_subgraph_slot_provided and not depth_option_provided:
        #     parser.error("At least one of the --depth|--child-depth|--parent-depth arguments are required "
        #                  "when using --hint-subgraph-slot")

        # hint_chain_enabled: bool = args.hint_chain_config
        # if hint_chain_enabled and hint_subgraph_enabled:
        #     parser.error("hint chain options and hint subgraph options were both enabled but only one can be enabled at a time. "
        #                  "Only provide options for one or the other or none at all")

        # hint_mode: HintMode = HintMode.HINT_GRAPH_MODE
        # if hint_subgraph_enabled:
        #     hint_mode = HintMode.HINT_SUBGRAPH_MODE
        # elif hint_chain_enabled:
        #     hint_mode = HintMode.HINT_CHAIN_MODE

        # TODO - Make loading data from disk only load the required files instead of all of them
        # Load required data from cached API data
        start_time = time.perf_counter()
        data_folder: str = args.data_folder
        room_data: RoomData = RoomData()
        room_data.load_room_data(data_folder)
        data_last_fetched = room_data.get_data_last_fetched()  # Used in a few places
        slot_mapping = room_data.get_slot_mapping()            # Used everywhere
        tracker = room_data.get_tracker()                      # Used in process_hints and filter_hints
        static_tracker = room_data.get_static_tracker()        # Used in item_link processing, can prob be moved to process_hints
        room_datapackages = room_data.get_room_datapackages()  # Only used in process_hints
        end_time = time.perf_counter()
        execution_time = end_time - start_time
        if verbose:
            print(f"Loading room data took {execution_time:.6f} seconds to run")

        # Validate slot id if it was provided
        # hint_subgraph_slot_id: int = -1

        # Validate slot name if it was provided
        # hint_subgraph_slot_name: str | None = args.hint_subgraph_slot
        # if hint_subgraph_slot_name:
        #     hint_subgraph_slot_id = get_slot_ids_from_names([hint_subgraph_slot_name], slot_mapping)[0]

        # Validate slot names to highlight exist
        # highlight_slots: list[str] = args.highlight_slots
        # slot_ids_to_highlight: list[int] = get_slot_ids_from_names(highlight_slots, slot_mapping)

        # Create output filename
        fetch_time: str = data_last_fetched["data_last_fetched"].strftime("%Y%m%d_%H%M%S")
        # output_filename: str = fetch_time
        # if args.output_filename is not None:
        #     output_filename = get_file_safe_name(f"{output_filename}_{args.output_filename}")

        if debug:
            print("Just after argument validation")
            print(f"\tdata_folder={data_folder}")
            # print(f"\thighlight_slots={highlight_slots}")
            # print(f"\tshow_entrances={show_entrances}")
            # print(f"\tshow_found_hints={show_found_hints}")
            # print(f"\tshow_goaled_slots={show_goaled_slots}")
            # print(f"\thint_subgraph_slot={hint_subgraph_slot_name}")
            # print(f"\tshow_parent_nodes={show_parent_nodes}")
            # print(f"\tparent_depth={parent_depth}")
            # print(f"\tshow_child_nodes={show_child_nodes}")
            # print(f"\tchild_depth={child_depth}")
            # print(f"\toutput_filename={output_filename}")
            print(f"\toutput_format={output_format}")
            print(f"\toutput_engine={output_engine}")
            print(f"\t\tgraph-rankdir={graph_rankdir}")
            print("")

            Path(f"{data_folder}/create-hint-graph-debug").mkdir(parents=True, exist_ok=True)

    # def create_hint_graph(self):
        # self._parse_arguments()

        # Validation done. Tell the user what type of hint graph will be created
        # action_string: str = ""
        # if hint_mode == HintMode.HINT_GRAPH_MODE or hint_mode == HintMode.HINT_SUBGRAPH_MODE:
        #     action_string += "Creating progression hint"
        #     if depth_option_provided:
        #         action_string += f" subgraph for slot {slot_mapping[hint_subgraph_slot_id-1].name} showing"
        #         if show_parent_nodes and show_child_nodes:
        #             action_string += f" parent nodes at depth {parent_depth} and child nodes at depth {child_depth}"
        #         elif show_parent_nodes:
        #             action_string += f" parent nodes at depth {parent_depth}"
        #         elif show_child_nodes:
        #             action_string += f" child nodes at depth {child_depth}"
        #     else:
        #         action_string += " graph for the entire multiworld"
        #     if highlight_slots:
        #         action_string += f"\n- And highlighting the following slots: {highlight_slots}"
        # elif hint_mode == HintMode.HINT_CHAIN_MODE:
        #     action_string += f"Creating hint chain(s) from {args.hint_chain_config}"
        # action_string += f" using layout engine {output_engine} and file format {output_format}"

        # if show_entrances:
        #     action_string += "\n- And showing entrance information"

        # if show_found_hints:
        #     action_string += "\n- And showing found hints"

        # if show_goaled_slots:
        #     action_string += "\n- And showing goaled slots"

        # print(action_string)

        # Load and validate the hint graph config file
        with open(args.hint_graph_config, "r") as f:
            hint_chain_data: dict[str, dict] = yaml.safe_load(f)
        _validate_yaml(args.hint_graph_config, f"{script_dir}/schema/hint-graph-schema.json")
        # hint_chain_config: HintGraphConfig = HintGraphConfig({
        #     hint_chain_name: [HintGraphConfig.HintChainOptions(**datum) for datum in hint_chain_list]
        #     for hint_chain_name, hint_chain_list in hint_chain_data.items()
        # })
        hint_graph_config: HintGraphConfig = HintGraphConfig({})
        for hint_graph_name, hint_config in hint_chain_data.items():
            for hint_type, hint_options in hint_config.items():
                hint_graph_config.hint_graph_options.setdefault(hint_graph_name, {})
                if hint_type == "hint_chains":
                    hint_graph_config.hint_graph_options[hint_graph_name][hint_type] = [HintGraphConfig.HintChainOptions(*hint_chain) for hint_chain in hint_options]
                elif hint_type == "hint_subgraphs":
                    hint_graph_config.hint_graph_options[hint_graph_name][hint_type] = [HintGraphConfig.HintSubgraphOptions(**hint_subgraph) for hint_subgraph in hint_options]
                elif hint_type == "hint_graph":
                    hint_graph_config.hint_graph_options[hint_graph_name][hint_type] = HintGraphConfig.HintGraphOptions(**hint_options)
        if debug:
            print(hint_graph_config)
            with open(f"{data_folder}/create-hint-graph-debug/hint-graph-config.json", "wb") as f:
                f.write(orjson.dumps(hint_graph_config.hint_graph_options, option=orjson.OPT_INDENT_2, default=orjson_default))

        # Process the hints or load it from disk
        hints: list[HintProcessed] | None = None
        if Path(f"{data_folder}/hints_last_processed.json").is_file() and Path(f"{data_folder}/hints.json").is_file():
            with open(f"{data_folder}/hints_last_processed.json", "rb") as f:
                hints_last_processed = orjson.loads(f.read())
            if "hints_last_processed" in hints_last_processed:
                hints_last_processed_time = datetime.fromisoformat(
                    hints_last_processed["hints_last_processed"]).replace(tzinfo=timezone.utc)
                if hints_last_processed_time >= data_last_fetched["data_last_fetched"]:
                    start_time = time.perf_counter()
                    with open(f"{data_folder}/hints.json", "rb") as f:
                        hints = [HintProcessed(**hint) for hint in orjson.loads(f.read())]
                    end_time = time.perf_counter()
                    execution_time = end_time - start_time
                    if verbose:
                        print(f"Loading hints from file took {execution_time:.6f} seconds to run")

        if hints is None:
            start_time = time.perf_counter()
            hints = self.process_hints(
                data_folder=data_folder,
                tracker=tracker,
                slot_mapping=slot_mapping,
                room_datapackages=room_datapackages)
            end_time = time.perf_counter()
            execution_time = end_time - start_time
            if verbose:
                print(f"Processing hints took {execution_time:.6f} seconds to run")

        start_time = time.perf_counter()
        hints_processed: list[PlayerHints] = self.filter_hints(
            hints=hints,
            tracker=tracker,
            slot_mapping=slot_mapping,
            show_found_hints=show_found_hints,
            show_goaled_slots=show_goaled_slots)
        end_time = time.perf_counter()
        execution_time = end_time - start_time
        if verbose:
            print(f"Filtering hints took {execution_time:.6f} seconds to run")

        # if hint_mode is HintMode.HINT_GRAPH_MODE or hint_mode is HintMode.HINT_SUBGRAPH_MODE:
            # Create the graph
            dot = pygraphviz.AGraph(directed=True, rankdir=graph_rankdir, strict=False)

            # Highlight nodes if they are called out even if they won't connect to the graph with current settings
            if slot_ids_to_highlight:
                for slot_id in slot_ids_to_highlight:
                    dot.add_node(hints_processed[slot_id].player_num,
                                 label=hints_processed[slot_id].node_name,
                                 color="darkgreen",
                                 fillcolor="darkgreen",
                                 style="filled",
                                 fontcolor="white")

            # Create list of nodes to show
            visited_nodes: set[int] = set()

            # Show all nodes if we're not looking for a specific subgraph.
            # Also remove the special Archipelago server slot 0 from the list
            if not show_child_nodes and not show_parent_nodes:
                visited_nodes.update([node.player_num for node in hints_processed if node.player_num != 0])

            # Show nodes that depend on us
            if show_child_nodes:
                nodes_to_visit: list[PlayerHints] = [hints_processed[hint_subgraph_slot_id]]
                nodes_next_loop: list[PlayerHints] = []
                visited_nodes_child: set[int] = set([hints_processed[hint_subgraph_slot_id].player_num])
                while child_depth > 0:
                    while nodes_to_visit:
                        current_node = nodes_to_visit.pop()
                        for hint in current_node.hints_to_find:
                            if hint.receiving_player not in visited_nodes_child:
                                visited_nodes_child.add(hint.receiving_player)
                                nodes_next_loop.append(hints_processed[hint.receiving_player])
                    # Reset for the next depth
                    nodes_to_visit = nodes_next_loop
                    nodes_next_loop = []
                    child_depth -= 1
                visited_nodes.update(visited_nodes_child)

            # Show nodes that we depend on
            if show_parent_nodes:
                nodes_to_visit: list[PlayerHints] = [hints_processed[hint_subgraph_slot_id]]
                nodes_next_loop: list[PlayerHints] = []
                visited_nodes_parent: set[int] = set([hints_processed[hint_subgraph_slot_id].player_num])
                while parent_depth > 0:
                    while nodes_to_visit:
                        current_node = nodes_to_visit.pop()
                        for hint in current_node.hints_to_receive:
                            if hint.finding_player not in visited_nodes_parent:
                                visited_nodes_parent.add(hint.finding_player)
                                nodes_next_loop.append(hints_processed[hint.finding_player])

                    # Reset for the next depth
                    nodes_to_visit = nodes_next_loop
                    nodes_next_loop = []
                    parent_depth -= 1
                visited_nodes.update(visited_nodes_parent)

            # Show the full graph/subgraph for all the nodes selected
            for index in visited_nodes:
                player = hints_processed[index]
                if player.has_hint:
                    dot.add_node(player.player_num, label=player.node_name)
                    for hint in player.hints_to_find:
                        if hint.finding_player in visited_nodes and hint.receiving_player in visited_nodes:
                            self._add_hint(dot, hint, merge_hints=merge_hints, show_entrances=show_entrances)

            # TODO - Figure out how this works with hint chains
            # Add item_link edges to all members in the group
            for item_link in static_tracker["groups"]:
                if dot.has_node(item_link["slot"]):
                    for member in item_link["members"]:
                        if dot.has_node(member):
                            dot.add_edge(u=item_link["slot"],
                                         v=member,
                                         label=f"{item_link["name"]} item_link")

            self._save_graph(dot, data_folder, output_filename, output_format, output_engine)
            print()

        # Hint chains!
        # elif hint_mode is HintMode.HINT_CHAIN_MODE:
            # print()

            # with open(args.hint_chain_config, "r") as f:
            #     hint_chain_data: dict[str, list] = yaml.safe_load(f)

            # _validate_yaml(args.hint_chain_config, f"{script_dir}/schema/hint-graph-schema.json")
            # hint_chain_config: HintGraphConfig = HintGraphConfig({
            #     hint_chain_name: [HintGraphConfig.HintChainOptions(**datum) for datum in hint_chain_list]
            #     for hint_chain_name, hint_chain_list in hint_chain_data.items()
            # })

            for name, config in hint_chain_config.hint_chain.items():
                dot = pygraphviz.AGraph(directed=True, rankdir=graph_rankdir, strict=False)
                self._hint_ids_in_graph = []

                print(f"Creating hint chain {name}")
                for config in config:
                    print(f"- Adding hint chain for slots {config.hint_chain_slots} in direction {config.direction}. "
                          f"search_last_slot={config.search_last_slot}")
                    hint_chain_slot_ids: list[int] = get_slot_ids_from_names(config.hint_chain_slots, slot_mapping)

                    # Add all slots to the hint chain
                    for slot_id in hint_chain_slot_ids:
                        dot.add_node(hints_processed[slot_id].player_num,
                                     label=hints_processed[slot_id].node_name)

                    # Find and add hints between each pair of slots
                    for slot1, slot2 in pairwise(hint_chain_slot_ids):
                        head_slot_id: int | None = None
                        tail_slot_id: int | None = None
                        if config.direction == HintGraphConfig.Direction.FINDER:
                            head_slot_id = slot1
                            tail_slot_id = slot2
                        elif config.direction == HintGraphConfig.Direction.RECEIVER:
                            head_slot_id = slot2
                            tail_slot_id = slot1

                        if head_slot_id is None or tail_slot_id is None:
                            raise RuntimeError("Unable to get slot ids")

                        edge_found = False
                        for hint in hints_processed[head_slot_id].hints_to_find:
                            if hint.finding_player == head_slot_id and hint.receiving_player == tail_slot_id:
                                self._add_hint(dot, hint, merge_hints=merge_hints, show_entrances=show_entrances)
                                edge_found = True
                        if not edge_found:
                            warnings.warn(f"No hints found where {get_slot_name_from_id(head_slot_id-1, slot_mapping)} "
                                          f"is finding a hint for {get_slot_name_from_id(tail_slot_id-1, slot_mapping)}")

                    if config.search_last_slot:
                        last_slot_id: int = hint_chain_slot_ids[-1]

                        hints_to_search: list[HintProcessed] = []
                        if config.direction == HintGraphConfig.Direction.FINDER:
                            hints_to_search = hints_processed[last_slot_id].hints_to_find
                        elif config.direction == HintGraphConfig.Direction.RECEIVER:
                            hints_to_search = hints_processed[last_slot_id].hints_to_receive

                        for hint in hints_to_search:
                            dot.add_node(hint.finding_player, label=hints_processed[hint.finding_player].node_name)
                            dot.add_node(hint.receiving_player, label=hints_processed[hint.receiving_player].node_name)
                            self._add_hint(dot, hint, merge_hints=merge_hints, show_entrances=show_entrances)

                output_filename = f"{fetch_time}_{name}"
                self._save_graph(dot, data_folder, output_filename, output_format, output_engine)
                print()

        # Remove old files from previous iterations of this script
        Path(f"{data_folder}/hints_processed.json").unlink(missing_ok=True)

    # def _main(self):
    #     self._parse_arguments()
    #     self.create_hint_graph(
    #         room_folder=self._room_folder,
    #         room_suuid=self._room_suuid,
    #         tracker_suuid=self._tracker_suuid,
    #         verbose=self._verbose,
    #         debug=self._debug)


if __name__ == "__main__":
    HintGrapher()._main()
