"""Commitments to the frozen #1809 roster, in processing order."""

from hashlib import sha256
import json
from pathlib import Path

BASELINE_COUNT = 51668
BLOCK_SIZE = 1000
SAMPLE_SIZE = 100
BUNDLED_ROSTER_SHA256 = (
    "d3563218c4d6bc0d9898d1dcda8f484c7307bc8375496c0244497f2813b8c38f"
)
ROSTER_SHA256 = "92bb80666823022dcce462bf314be8db35db3290450e8b3f9c6e0bae7d93e0de"
PILOT_SHA256 = "e82281548b26d24322492d957bdfbcc9545d162e13272a569a7b7ccb6ebe1316"
PROMPT_SHA256 = "7da7754aa8137743dc7e06fff32e96106b977cfb1e7f97ab95509ee7a29c96b5"
SOURCE_SHA256 = {
    "event_facts": "b16b57d7e7d6aba85fc7cdd3511ccba0840bb3d1c84e83c0d68e1d9bed7a91c6",
    "junk_flags": "b39f7a88e270aaa8b797cb3f0c57d059680551f1bd8e21b1e418792b2014600e",
    "writer": "59f747c65f611dfb764553f3b34c155be2785f951df33983f4326873872bb7cf",
}
BLOCK_SHA256 = (
    "e82281548b26d24322492d957bdfbcc9545d162e13272a569a7b7ccb6ebe1316",
    "c644d9278010dd8da8bf036484c294a950c9e0a20056850ce493a2d0778c72c8",
    "0106264c5afb75c2c5e9f5657d522b5299c685d82cbc5cbe237b042593484d63",
    "6e74520980b989af0a7c3d3484fa9f4d3345722d9905292a9992d8d08a89f419",
    "8db3219ec8ab4389edbc75b5b05ecf97ca744d1ca99f69e77bbf83d6c7eec5de",
    "85add4a45914e06183d0ad691428e51fc9b2d60d6d58de318bfd0889d2d438cc",
    "35f05d8908eaad95a334f0af11f75ec4fa58bc761288d7c154dc72eaecf46da7",
    "ea05797b5d65d03f27f242e7633eff8cb84fbfcdc0cfd184c860c561bf8d68ff",
    "cf98b304c62d03ac6882849d2f3ee85370dd1db83e29c791a61e1afbe404388a",
    "b466a97c0835ffe3043edc98953179de551144a5a75426b32bec985954565659",
    "55ef06f928ddc54ea5c9b2aa15bee683e2f5dcf99801b91b6dfc8990cb1afb76",
    "570689dee1732b45c2d39ed86f768e171b8ea5f89ae51cf27825d9cf41b235b4",
    "c0e1d6fa298b2e3df6b3ed3399b7bf62b58c4affa0f22bbd2134d35ec00c82b9",
    "f60253929f8d9b331310b4142f019b92f5e519e095cfce479fa544657af4855a",
    "61b36e47b51aa4c2e5134624024675a6f62ef08d2a0b9599af5f9f97a83d581e",
    "980702ccbf6849ebfb8e918b55d073a83051a88252b8b265f19b618068f2b0b8",
    "b8e9204b392a487240adf798d5f34cc408a4ef7eb264d2be03e1f32bfb536a24",
    "b56677ceb472d6db5065825eb019c0cfe4297f024fd71aa192c75f606380666d",
    "8a2d985b8289c5c5feafe2fd6d0beacede6ada6e3a106f61705a0098ce662888",
    "53bec32781e90ecea1da120039b400d6e54ead4c8810b278733675f272e97515",
    "749d159bccf42187d2a607027c7b81a4a94a2e24d89021891d7bce3a039c3d6c",
    "2ffff6cb8e0d559ecd7f9dc6c0d1dc6e23134214061a5ea8d6a61613c4339d4f",
    "9b98d7d04ff4f9a58128531539612a071f2a297a90181369edf0db4b0980f7d8",
    "bd975b26c239025cf43165a57e2896b762c4e63134efa0e521bea45352a88a6f",
    "e1cf2807aa45654318564a0e9a88f47da883f95ce2912062dbd39f32206b73e7",
    "2daa607cb2053742df8ed936d2e5e4fc8a847f130521ff5c0b0038afca388305",
    "5d6a86f158116a0a7998ef4fce09a2c6ea3a94f824d443f215eb38032739c457",
    "2206acdcc64d3023ac7a4b927e73d78a1a5355cdf89eae41af7d7160032b552a",
    "e1f110cfd183710475621635de1bd7e666072f680679452d42e90086098067fe",
    "cafb3efd761e22d34841ca66a0715b8f7853ebb4b88af86c6266ebb1c868157a",
    "e04e046176935b44231227510f04935431c97d70d7a214ea0d1c3e077cc00be3",
    "b5a55c80f541372c4a0b749088be1f76b80421d4e6037e458642d0a7b6121d78",
    "3402c70c8267d1812810fe0843ee4d5b8e056659b043c984f8ce26b482331f4d",
    "00fc252250b3ad390e14c3d5efcc0f0d5d4f39916f99b2ea48dc9408d405064b",
    "6e45b40cb52b6cf028d7577d420312bfc2e9e434b8c25282d2cc6eb833f0acf0",
    "f5c5903ebb9417d04d66522a2befa67b14fe46aef52dab3c3501558cfec18c79",
    "94b04f5096ecb216d9b31da3b018db940c3db8f82a7c9e9868cb2c0fbfa04dc2",
    "b898d015b2a3a59febf91f0eeacb809fac02693879031fce3d42902f0f92141e",
    "af76277525c3d2f34b84eab9f17401ff6789c3d3a117c4c7a3e0677daa4c7e2a",
    "a1ad1a014a2251074c2dc8eaf4fffc236ecc9825b7529ef3348981e0cd59b648",
    "4c969d71c48aeaf0e3d1aa3ffc42b14cafa80763a407c2dccb9a08197290fb19",
    "183a4b24ae0e15d87eedf69eeb2909165d75ba2322fcd6afa54332956879e11e",
    "5961231c99e1e2a8e4be20e224ccf96245a7b3ea21bf6b331cf94ecea2e22c14",
    "77e555d377d0d6dcf651bcfbf51b6137f6c6f3e45bed8622e76383a6c783e5b9",
    "673a7d2b2a2471e817176c95be07ed42c0e79e18e490f9ce72d3523a2813d7e4",
    "a6c4bf949d7e3db4b52e875d442fa9bfd87f7d2744c2eb11cadc2866cd3a82dc",
    "c121b6f364c295da8e9e15b38d9a2e3ece119f658667d5db28a5605389b7663d",
    "c26994fb048e560a6f320f3d297739265398085484eb21e7cbd1eb5afb967c53",
    "ae7879c3be9bcdd5bd200e2818b0f48ca4076b93e578c443b8cb718cd4d2df81",
    "050fc890a150aa43b032272b2333e8d1d9d52fb0b6b98f722eac096231a022f7",
    "5067b30c3062295a89518836411b1e364819e317dffe78f77704d0c77a44061d",
    "f7979778b526bc854c3480d893e6640e0143573e232581d04beaaee41abd315e",
)


def approved_block(start: int, end: int, ids: list[int]) -> bool:
    if not 0 <= start < end <= BASELINE_COUNT:
        return False
    index = start // BLOCK_SIZE
    block_start = index * BLOCK_SIZE
    block_end = min(BASELINE_COUNT, block_start + BLOCK_SIZE)
    if end > block_end or len(ids) != block_end - block_start:
        return False
    if any(type(market_id) is not int or market_id < 1 for market_id in ids):
        return False
    actual = sha256("".join(f"{market_id}\n" for market_id in ids).encode()).hexdigest()
    return actual == BLOCK_SHA256[index]


def load_roster() -> dict:
    """Load the immutable roster and sampling inputs shipped with this run."""
    raw = Path(__file__).with_name("frozen_roster.json").read_bytes()
    if sha256(raw).hexdigest() != BUNDLED_ROSTER_SHA256:
        raise ValueError("bundled coverage roster checksum differs")
    roster = json.loads(raw)
    if len(roster["roster_ids"]) != BASELINE_COUNT:
        raise ValueError("bundled coverage roster length differs")
    return roster
