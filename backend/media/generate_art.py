"""Idempotent art asset generator for ReadQuest Chapter 1 using gemini-nano-banana-3."""

from __future__ import annotations

import argparse
import io
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.media.gemini_client import create_client, generate_image_bytes
from backend.media.image_utils import save_image_as_webp

MEDIA_ART_DIR = ROOT_DIR / "data" / "media" / "art"

STYLE_BIBLE = (
    "Warm whimsical children's picture-book gouache and soft felt-puppet theatrical "
    "illustration, cozy hand-painted brushstrokes, joyful kid-friendly expressions, "
    "bright pastel and jewel tones, soft warm lighting. "
    "CRITICAL: strictly ZERO text, ZERO letters, ZERO words, ZERO numbers, "
    "ZERO captions, and ZERO written signs anywhere in the image."
)

ISOLATED_CUTOUT_STYLE = (
    "Single centered whimsical storybook sticker/prop illustration isolated on a "
    "completely flat pure solid white (#FFFFFF) background, crisp clean edges, "
    "no drop shadow on the background, no frame, no border, no extra clutter, "
    "warm children's gouache and felt craft style. "
    "CRITICAL: strictly ZERO text, ZERO letters, ZERO numbers, ZERO words."
)

# Canonical character descriptions for cross-scene consistency
CHAR_PAM = (
    "Pam, a cheerful storybook rainbow princess with warm brown skin, puffy dark curls "
    "with colorful rainbow hair clips, a pastel rainbow-tiered dress, and a kind bright smile"
)
CHAR_PIP = (
    "Pip, a tiny joyful giggle fairy with rosy cheeks, sunny blonde pigtails, "
    "shimmering translucent pastel wings, a mint-green petal dress, and a star-tipped wand"
)
CHAR_GUS = (
    "Gus, an original fuzzy cobalt-blue felt hand puppet with big expressive googly eyes, "
    "a messy tuft of bright orange yarn hair, a soft round red felt nose, and a wide cheerful hinged smile"
)
CHAR_MIM = (
    "Mim, an original fuzzy magenta felt hand puppet diva with fluffy plum yarn curls, "
    "a tiny sparkly gold star hairclip, big expressive googly eyes with playful lashes, and a radiant hinged smile"
)
CHAR_FISH = (
    "a cute plump bubblegum-pink cartoon fish with big friendly eyes, sparkly coral fins, and a joyful grin"
)


@dataclass(frozen=True)
class ArtSpec:
    group: str
    rel_path: str
    aspect_ratio: str
    prompt: str
    cutout_alpha: bool = False
    target_size: tuple[int, int] | None = None


def build_static_specs() -> list[ArtSpec]:
    """Return specs for companions, realms, stickers, props, and silly scenes."""
    specs: list[ArtSpec] = [
        # 2.2 Companions (4)
        ArtSpec(
            group="companions",
            rel_path="companions/pam.webp",
            aspect_ratio="1:1",
            target_size=(768, 768),
            prompt=(
                f"Head-and-shoulders storybook portrait of {CHAR_PAM}, wearing a tiny subtle gold headband, "
                "looking warmly at the viewer, centered comfortably with breathing room inside a clean "
                "solid soft warm cream-pastel background (#FFF8EE) with zero borders or frames. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="companions",
            rel_path="companions/pip.webp",
            aspect_ratio="1:1",
            target_size=(768, 768),
            prompt=(
                f"Upper-body storybook portrait of {CHAR_PIP}, giggling brightly while holding her "
                "tiny star wand, centered comfortably with breathing room inside a clean solid soft "
                "warm mint-cream pastel background (#F4FBF7) with zero borders or frames. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="companions",
            rel_path="companions/gus.webp",
            aspect_ratio="1:1",
            target_size=(768, 768),
            prompt=(
                f"Theatrical waist-up portrait of {CHAR_GUS}, stitched fuzzy felt fabric texture clearly visible, "
                "no human hands visible, centered comfortably inside a clean solid soft warm sky-cream "
                "pastel background (#F3F8FF) with zero borders or frames. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="companions",
            rel_path="companions/mim.webp",
            aspect_ratio="1:1",
            target_size=(768, 768),
            prompt=(
                f"Theatrical waist-up portrait of {CHAR_MIM}, stitched fuzzy felt fabric texture clearly visible, "
                "posing cheerfully like a stage singer, no human hands visible, centered comfortably inside a clean "
                "solid soft warm blush-cream pastel background (#FFF4FA) with zero borders or frames. "
                + STYLE_BIBLE
            ),
        ),
        # 2.3 Realms & Sticker Castle (4)
        ArtSpec(
            group="realms",
            rel_path="realms/realm_1.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook landscape of Rainbow Meadow: rolling emerald green hills, "
                "giant colorful pastel wildflowers, a gentle sparkling turquoise stream with stepping stones, "
                "fluffy cream clouds, and a glowing rainbow arching across a bright golden morning sky. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_2.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook landscape of Fairy Cake Castle: a whimsical pastel castle "
                "shaped like frosted vanilla and berry celebration cakes with candy-striped spires, whipped cream "
                "clouds, glowing fairy lanterns, and a winding rainbow cobblestone path beside a sparkling lake. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_3.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook scene of Fuzzy Puppet Theater: an enchanting cozy outdoor "
                "puppet theater plaza with grand plush crimson velvet stage curtains, carved wooden arches, "
                "golden star garlands, glowing warm fairy string lights, and colorful blank bunting pennants. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_4.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook scene of Cozy Thimble Garden: a magical sunny garden path "
                "with oversized pastel stepping stones, glowing teal and mint flowerbeds, a whimsical wooden bubble "
                "bath tub shaped like a giant teacup surrounded by floating iridescent soap bubbles, and warm fairy "
                "lanterns. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_5.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook landscape of Starlight Kite Meadow: tall whimsical emerald pine "
                "trees on sunlit grassy hills, colorful diamond kites with long ribbon tails soaring through a bright "
                "pastel sky, sparkling golden firefly stars, and a cozy winding bike path. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_6.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook landscape of Rainbow Rose Cove: a dreamy turquoise seaside cove "
                "framed by blooming giant pastel pink and ruby roses, warm golden sand dunes, a charming pastel wooden "
                "dock with rope lanterns, and gentle sparkling ocean waves. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_7.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook scene of Duck Bell Pond: a cheerful sunny pond beside a mossy "
                "green hill, a whimsical stone wishing well with a shiny golden bell hanging above it, smooth stepping "
                "rocks, cute fluffy yellow ducks paddling among lily pads, and soft fluffy clouds. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/realm_8.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide panoramic children's storybook scene of Whisper Wing Treehouse: an enchanting sunlit treehouse "
                "kingdom nestled in giant blossoms high above sparkling clouds, colorful bird wings and musical wind "
                "chimes swaying gently, a cozy wooden sky bridge, and a distant smiling white whale leaping in a "
                "shimmering lagoon below. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/sticker_castle.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 enchanted storybook castle courtyard terrace ready for decorating: grand pastel "
                "sandstone and lavender castle walls with open archways, sunny green lawn terraces, cozy empty "
                "courtyard flagstones, fluffy sky clouds above, and distant rainbow hills. Spacious uncluttered "
                "composition so kids can place stickers anywhere, with NO characters or stickers already placed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/bg_starry_ballroom.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 enchanted storybook palace ballroom ready for decorating: tall arched pastel windows "
                "showing a twilight starry sky, sparkling crystal chandeliers, glossy cream-and-lavender checkered "
                "marble floor, soft velvet drapes, golden garlands. Spacious uncluttered composition so kids can "
                "place stickers anywhere, with NO characters or stickers already placed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/bg_mermaid_lagoon.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 cheerful sunlit shallow underwater mermaid lagoon ready for decorating: crystal-clear "
                "turquoise water with warm golden sunbeams, smooth pastel pink sand floor, gentle coral arches and "
                "giant pearly clamshells framing the sides, tiny floating bubbles. Spacious uncluttered composition "
                "so kids can place stickers anywhere, with NO characters or fish already placed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/bg_fairy_garden.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 magical sunlit fairy garden meadow ready for decorating: lush soft emerald grass clearing, "
                "curving stepping-stone path, oversized pastel wildflowers and toadstools framing the edges, tiny "
                "glowing fairy lanterns hanging from mossy willow branches, warm golden afternoon light. Spacious "
                "uncluttered composition so kids can place stickers anywhere, with NO characters already placed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/bg_cloud_kingdom.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 dreamy pastel Cloud Kingdom in the sky ready for decorating: fluffy cream and blush "
                "cotton-candy cloud terraces, gentle pastel rainbow bridges arching into the distance, tiny golden "
                "stars twinkling in a sunny sky-blue backdrop. Spacious uncluttered composition so kids can place "
                "stickers anywhere, with NO characters already placed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="realms",
            rel_path="realms/bg_cozy_treehouse.webp",
            aspect_ratio="16:9",
            target_size=(1280, 720),
            prompt=(
                "Wide 16:9 cozy sunlit wooden treehouse terrace ready for decorating: spacious warm honey-wood deck "
                "with carved railings nestled in gentle flowering tree branches, colorful blank pastel bunting flags "
                "overhead, soft pillows along one corner, overlooking sunny rolling meadow hills. Spacious uncluttered "
                "composition so kids can place stickers anywhere, with NO characters already placed. "
                + STYLE_BIBLE
            ),
        ),
        # 2.4 Stickers (20)
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_crown.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A sparkly golden princess crown set with bright rainbow-colored oval gemstones and little star tips. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_wand.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A magical golden star-tipped fairy wand tilted diagonally with fluttering pastel rainbow ribbons. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_unicorn.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A cute chubby smiling cream-pastel baby unicorn sitting happily with a rainbow-striped mane and golden horn. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_cupcake.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A joyful tall bakery cupcake in a pastel striped wrapper topped with swirling rainbow frosting, sprinkles, and a bright red cherry. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_rainbow.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A cheerful pastel rainbow arc resting between two fluffy smiling cream clouds with little golden stars. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_puppet.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "An original adorable sunny-yellow fuzzy felt hand puppet character with teal yarn hair, googly eyes, and a happy smile. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_butterfly.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A symmetrical joyful fairy butterfly with vibrant magenta, turquoise, and gold patterned wings. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_castle_flag.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A festive royal purple and gold pennant castle flag fluttering on a little golden pole with a star finial and a small painted heart emblem (no letters). "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_mermaid.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A cute smiling storybook baby mermaid with wavy coral hair, a shimmering turquoise-and-pink scaled tail, and a tiny pearl shell tiara waving joyfully. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_dragon.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "An adorable chubby friendly baby dragon in pastel mint-green and lavender scales with tiny rounded golden wings, rosy cheeks, and a happy gentle smile. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_narwhal.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A plump joyful pastel periwinkle baby narwhal with a tiny golden spiral horn, rosy cheeks, and a splash of shimmering rainbow bubbles. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_kitty.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A fluffy cute cream-and-peach cartoon kitten sitting happily wearing a tiny sparkly pink bow and a golden star collar. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_puppy.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "An adorable floppy-eared golden cartoon puppy sitting cheerfully with a big pastel turquoise polka-dot ribbon bow and happy sparkling eyes. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_balloon.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A whimsical pastel striped hot air balloon decorated with tiny golden stars and a cozy woven wicker basket ready for floating in a storybook sky. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_chest.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "An open cute wooden and gold storybook treasure chest overflowing with colorful sparkling pink, aqua, and amber gems and little golden stars. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_teapot.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A charming pastel pink porcelain fairy teapot decorated with tiny painted daisies, gold trim, and a puff of glittery heart steam from the spout. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_book.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A magical open jewel-toned purple storybook with thick blank cream pages glowing with floating golden stars and tiny pastel sparkles rising from the center (strictly zero text or letters). "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_owl.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A cozy plump friendly lavender-and-cream felt storybook owl wearing tiny round gold eyeglasses and a snug knit rainbow scarf. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_toadstool.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A whimsical fairy toadstool cottage with a bright berry-red white-polka-dot mushroom roof, a cozy curved yellow wooden door, tiny glowing windows, and pastel flowers around the base. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_ice_cream.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "A joyful tall waffle ice cream cone with three swirled pastel rainbow scoops (strawberry pink, mint green, sunny vanilla), rainbow sprinkles, and a glossy red cherry on top. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_pam.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                f"Full-body cheerful storybook illustration of {CHAR_PAM}, standing happily and waving with one hand, wearing pastel shoes (without a big crown so kids can place one on her head). "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_pip.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                f"Full-body cheerful storybook illustration of {CHAR_PIP}, fluttering playfully in mid-air holding her glowing star-tipped fairy wand. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_gus.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                f"Full-body cheerful storybook illustration of {CHAR_GUS}, standing upright in a joyful goofy puppet pose waving both fuzzy blue hands. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="stickers",
            rel_path="stickers/sticker_mim.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                f"Full-body cheerful storybook illustration of {CHAR_MIM}, striking a joyful playful stage star pose with open hands and warm felt puppet texture. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        # 2.5 Companion Props (4)
        ArtSpec(
            group="props",
            rel_path="props/prop_tiara.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "Front-facing sparkly gold star tiara headband studded with pastel pink and aqua jewels, centered horizontally. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="props",
            rel_path="props/prop_wings.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "Front-facing symmetrical pair of shimmering translucent pastel iridescent fairy wings spread wide open. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="props",
            rel_path="props/prop_glasses.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "Front-facing chunky whimsical pastel teal star-rimmed round eyeglasses with pale sky-tinted translucent lenses. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        ArtSpec(
            group="props",
            rel_path="props/prop_bowtie.webp",
            aspect_ratio="1:1",
            cutout_alpha=True,
            target_size=(512, 512),
            prompt=(
                "Front-facing oversized cheerful felt bow tie in rainbow pastel polka dots with tidy stitched center knot. "
                + ISOLATED_CUTOUT_STYLE
            ),
        ),
        # 2.8 Silly Sentence Minimal-Pair Illustrations (12)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_fish_shop.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} wearing cool dark sunglasses, perched behind a cheerful wooden counter inside a tiny sunny toy shop filled with colorful balls, blocks, and plush toys. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_fish_ship.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} wearing a tiny sailor cap and steering a big bright red painted wooden toy ship across sparkling blue bathwater waves. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_fish_dish.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} splashing happily with sparkling water droplets inside a giant fancy bright red polka-dot ceramic teacup dish on a sunny table. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_pip_shell.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} sitting triumphantly on top of a giant glowing pink and iridescent rainbow seashell on a sunny pastel sandy beach. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_fish_cape.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} zooming joyfully through sunny clouds wearing a dramatic flowing bright red superhero cape fluttering behind it. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_pam_cake.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} cheerfully swirling pink frosting onto a huge towering pastel birthday cake on a picnic table beside a sparkling blue lake. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_mim_gate.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} happily waving a bright red cone party hat with pompoms while standing beside an ornate sparkly flower-covered garden gate. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_gus_cave.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} sitting cross-legged and playing a cheerful colorful wooden board game with dice inside a cozy cave glowing with pastel amethyst and teal crystals. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_chick_chip.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A plump adorable fluffy yellow baby chick wearing a tiny smile, sitting proudly on top of a giant golden wavy crunchy potato chip on a picnic plate. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_gus_mim_cake.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} and {CHAR_MIM} side by side at a cozy kitchen table happily chopping and scooping a rich chocolate layer cake with big wooden spoons. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_pip_chest.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} perched playfully with her star wand guarding a big bright red and gold wooden treasure chest overflowing with shiny gems on a wooden ship deck. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_pam_chick.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} smiling warmly and chatting and laughing with a cute fluffy pink baby chick perched on a bright golden storybook garden gate. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_gus_bath.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} laughing happily while taking a silly bubble bath inside a giant pastel porcelain soup dish overflowing with fluffy soap bubbles and a tiny rubber duck. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_pam_path.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} kneeling happily beside a sunny cobblestone garden path pointing in delight at a cute fuzzy bright red cartoon moth fluttering above the flowers. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_pip_math.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} and {CHAR_MIM} sitting together cheerfully on a big thick woven rainbow picnic mat having tea and giggling in a sunny garden. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_chick_bath.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A funny slim fluffy yellow baby chick wearing a tiny towel hopping joyfully into a sparkling pastel bubble bath tub surrounded by floating rainbow bubbles. "
                + STYLE_BIBLE
            ),
        ),
        # Chapter 2 — Unit 5 (i_e)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_pam_kite.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} holding a kite string while laughing playfully at a big bright red diamond kite tangled happily in the leafy branches of a tall emerald pine tree. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_gus_bike.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} wearing a tiny star helmet pedaling a big bright red bicycle with colorful handlebar streamers down a sunny garden stepping-stone path. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_pip_hive.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} giggling mischievously while tucking five tiny frosted chocolate party cupcakes inside a cozy golden beehive hanging from a tree branch. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_fish_dime.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} polishing a big sparkling silver coin with a soft cloth inside a pretty pastel teacup dish surrounded by tiny star sparkles. "
                + STYLE_BIBLE
            ),
        ),
        # Chapter 2 — Unit 6 (o_e & u_e)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_gus_cone.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} smiling wide on a sandy beach inside a turquoise seaside cove while holding a giant red waffle ice cream cone piled high with pastel scoops. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_pam_rose.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} gently placing a big blooming ruby-red rose behind the ear of a cute friendly little fuzzy gray-brown cartoon mule smiling in a flower meadow. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_pip_bone.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} using a tiny pastel garden shovel to dig up a huge comical white cartoon dog bone next to a candy-striped wooden pole on a sunny hill. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_mim_tune.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} singing joyfully with colorful floating musical notes while standing on top of a giant sparkling pastel toy cube on a sunny stage. "
                + STYLE_BIBLE
            ),
        ),
        # Chapter 2 — Unit 7 (ck & Floss)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_duck_sock.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A cute fluffy yellow storybook duck perched proudly on a big smooth gray pond rock wearing one oversized bright red knitted sock on its webbed foot. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_pam_bell.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} cheerfully tapping a big gleaming golden storybook bell hanging from a floral arch at the top of a sunny green hill with musical sparkles. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_gus_moss.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} relaxing happily on a cushion of lush thick emerald green moss beside a charming little stone wishing well decorated with wildflowers. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_pip_puff.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} waving her star wand to conjure a giant fluffy pastel cloud puff rising playfully out of a big pearly pink seashell. "
                + STYLE_BIBLE
            ),
        ),
        # Chapter 2 — Unit 8 (wh & ng)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_whale_ring.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A friendly joyful big snow-white cartoon whale splashing playfully in a sparkling turquoise cove while balancing a shiny golden star ring on its nose. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_duck_king.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A cute fluffy yellow storybook duck wearing a tiny royal golden crown and red velvet cape standing proudly beside a big shining round golden gong. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_pip_wing.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} singing happily with colorful musical sparkles while perched on a giant feathery pastel rainbow bird wing floating among soft clouds. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_gus_bang.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} enthusiastically tapping a giant gleaming golden gong with a soft red mallet while {CHAR_MIM} sings joyfully beside him with floating sparkles. "
                + STYLE_BIBLE
            ),
        ),
        # Extra variety — Units 1–8 (16 more)
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_gus_shed.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} smiling proudly while holding up {CHAR_FISH} inside a cozy wooden garden shed filled with pastel flowerpots, watering cans, and warm sunbeams. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u1_mim_dish.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} playfully hopping with both arms up on top of a giant colorful polka-dot ceramic dish in the middle of a sunny whimsical toy shop. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_pip_cape.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PIP} happily wearing a bright flowing red superhero cape while fluttering aboard a big cheerful wooden toy ship sailing across sparkling blue waves. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u2_fish_cake.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} wearing a fluffy white chef hat and carefully decorating a tall pastel frosted birthday cake right beside an ornate flower-covered garden gate. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_gus_chip.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} giggling cheerfully on the wooden deck of a big toy ship while holding up one giant bright red wavy crunchy potato chip like a prize. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u3_mim_chick.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} gently booping and smiling at a plump adorable fluffy yellow baby chick standing proudly on top of a big bright red ceramic dish. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_fish_bath.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} grinning happily in a sparkling bubble bath tub overflowing with fluffy soap bubbles and rubber ducks tucked inside a cozy sunny wooden garden shed. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u4_mim_moth.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} cheerfully waving hello to a cute plump fuzzy pastel-and-red cartoon moth fluttering gracefully inside a bright whimsical toy shop. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_mim_kite.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} pedaling joyfully down a sunny meadow path on a big bright shiny bicycle while flying a giant red diamond kite with rainbow ribbons behind her. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u5_chick_pine.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                "A plump adorable fluffy yellow baby chick giggling while peeking out from a cozy branch of a tall emerald pine tree hiding five golden crunchy potato chips. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_gus_rope.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_GUS} hopping excitedly with a looping jump rope while balancing on top of a giant sparkling pastel toy cube in a sunny meadow. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u6_fish_rose.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} giggling cross-eyed while balancing a blooming cute ruby-red rose right on the tip of its cartoon nose beside sparkling pastel water bubbles. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_mim_duck.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} happily cradling a cute smiling bright red rubber duck nestled inside a giant glowing pearly pink seashell on a sunny pastel beach. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u7_fish_sock.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_FISH} joyfully hopping up a sunny green wildflower hill while wearing one giant cozy knitted bright red polka-dot sock on its tail fin. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_pam_whale.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_PAM} smiling and waving warmly from a wooden dock at a friendly joyful big snow-white cartoon whale splashing happily while wearing a shiny golden bell ribbon. "
                + STYLE_BIBLE
            ),
        ),
        ArtSpec(
            group="silly",
            rel_path="silly/silly_u8_mim_king.webp",
            aspect_ratio="4:3",
            target_size=(800, 600),
            prompt=(
                f"{CHAR_MIM} singing joyfully with colorful floating musical notes to a cute fluffy yellow storybook duck wearing a tiny royal golden crown and red velvet cape. "
                + STYLE_BIBLE
            ),
        ),
    ]
    return specs


def build_book_specs() -> list[ArtSpec]:
    """Build Showtime mini-book page specs from backend.curriculum."""
    from backend.curriculum import BOOK_BY_ID

    book_settings = {
        "book_u1": "Setting: sunny Rainbow Meadow, turquoise creek, bright red toy wooden ship, giant pink seashell, and cozy wooden fish shop.",
        "book_u2": "Setting: Fairy Cake Castle beside a sparkling lake, pastel garden gate, glowing crystal cave, and sunny wooden crate.",
        "book_u3": "Setting: wooden toy ship deck and cozy Fuzzy Puppet Theater with warm lantern lights.",
        "book_u4": "Setting: Cozy Thimble Garden with a sunny stepping-stone path, big red bubble bath tub, thick rainbow mat, cute red moth, and fluffy baby chick.",
        "book_u5": "Setting: Starlight Kite Meadow with tall emerald pine trees, a big red kite, red bicycle on a sunny path, five cupcakes, and a shiny silver coin.",
        "book_u6": "Setting: Rainbow Rose Cove beside sparkling turquoise water, blooming red roses, a cute brown cartoon mole peeking from a cozy burrow, red ice cream cone, and glowing pastel toy cube.",
        "book_u7": "Setting: Duck Bell Pond with a mossy green hill, cute fluffy yellow duck wearing a red sock, stone wishing well, gleaming golden bell, and big smooth pond rock.",
        "book_u8": "Setting: Whisper Wing Treehouse overlooking a sparkling turquoise cove, a friendly big white whale, a cute royal yellow duck king in a red cape, a gleaming golden gong, and musical sparkles.",
    }
    specs: list[ArtSpec] = []
    for book_id in ("book_u1", "book_u2", "book_u3", "book_u4", "book_u5", "book_u6", "book_u7", "book_u8"):
        book = BOOK_BY_ID.get(book_id)
        if not book:
            continue
        pages = book.get("pages", [])
        title = book.get("title", book_id)
        setting = book_settings.get(book_id, "")
        for idx, page in enumerate(pages, start=1):
            page_text = page.get("text", "") if isinstance(page, dict) else str(page)
            specs.append(
                ArtSpec(
                    group="books",
                    rel_path=f"books/{book_id}_p{idx}.webp",
                    aspect_ratio="4:3",
                    target_size=(960, 720),
                    prompt=(
                        f"Children's storybook page illustration for '{title}' (page {idx} of 5). "
                        f"Illustrate this exact scene faithfully and playfully: \"{page_text}\". "
                        f"{setting} "
                        f"Keep character designs consistent: {CHAR_PAM}; {CHAR_PIP}; {CHAR_GUS}; {CHAR_MIM}; {CHAR_FISH}; and a plump cute fluffy yellow baby chick. "
                        + STYLE_BIBLE
                    ),
                )
            )
    return specs


def is_valid_webp(path: Path, min_dim: int = 128) -> bool:
    """Verify file exists, parses as a real WebP, and meets minimum dimensions."""
    if not path.is_file() or path.stat().st_size < 512:
        return False
    try:
        with Image.open(path) as img:
            if img.format != "WEBP":
                return False
            w, h = img.size
            img.verify()
        return w >= min_dim and h >= min_dim
    except Exception:  # noqa: BLE001
        return False


def border_floodfill_alpha(img: Image.Image) -> Image.Image:
    """Remove solid bright background connected to image borders while keeping interior whites intact."""
    rgba = img.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8)
    h, w, _ = arr.shape
    rgb = arr[:, :, :3].astype(np.int16)

    # Sample the 4 corner patches to estimate background RGB
    corners = np.concatenate(
        [
            rgb[:8, :8].reshape(-1, 3),
            rgb[:8, -8:].reshape(-1, 3),
            rgb[-8:, :8].reshape(-1, 3),
            rgb[-8:, -8:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_rgb = np.median(corners, axis=0)
    # Only apply border cutout if background is light/pastel-white
    if float(np.mean(bg_rgb)) < 215.0:
        return rgba

    dist = np.sqrt(np.sum((rgb - bg_rgb) ** 2, axis=2))
    bright_neutral = (np.min(rgb, axis=2) >= 210) & ((np.max(rgb, axis=2) - np.min(rgb, axis=2)) <= 36)
    bg_candidate = (dist <= 38.0) & bright_neutral

    visited = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))

    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and bg_candidate[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    alpha = arr[:, :, 3].astype(np.float32)
    alpha[visited] = 0.0

    # Soften 1px fringe bordering the transparent region to avoid jagged white halos
    padded = np.pad(visited, 1, mode="constant", constant_values=True)
    touching_bg = (
        (~visited)
        & (padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:])
    )
    edge_soft = touching_bg & (dist <= 72.0) & (np.min(rgb, axis=2) >= 185)
    alpha[edge_soft] = np.clip((dist[edge_soft] - 25.0) / 47.0, 0.15, 1.0) * 255.0

    arr[:, :, 3] = np.clip(alpha, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def save_processed_webp(raw_bytes: bytes, dest: Path, spec: ArtSpec) -> None:
    """Decode generated image bytes, optionally apply alpha cutout & resize, and save lossy WebP atomically."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img.load()
        if spec.cutout_alpha:
            processed = border_floodfill_alpha(img)
        else:
            processed = img.convert("RGB")
        if spec.target_size:
            processed = processed.resize(spec.target_size, Image.Resampling.LANCZOS)
        save_image_as_webp(processed, dest)


def generate_one(client, spec: ArtSpec, force: bool = False) -> tuple[str, str]:
    """Generate a single image if missing/invalid or forced."""
    dest = MEDIA_ART_DIR / spec.rel_path
    if not force and is_valid_webp(dest):
        return spec.rel_path, "cached"

    raw_bytes, _mime = generate_image_bytes(
        client,
        spec.prompt,
        aspect_ratio=spec.aspect_ratio,
    )
    save_processed_webp(raw_bytes, dest, spec)
    return spec.rel_path, "generated"


def collect_specs(groups: Iterable[str], only: str | None = None) -> list[ArtSpec]:
    group_set = {g.strip() for g in groups if g.strip()}
    all_specs = build_static_specs() + build_book_specs()
    if "all" not in group_set:
        all_specs = [s for s in all_specs if s.group in group_set]
    if only:
        all_specs = [s for s in all_specs if only in s.rel_path]
    return all_specs


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate ReadQuest art assets as lossy high-quality WebP.")
    parser.add_argument("--force", action="store_true", help="Regenerate existing valid WebP images.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum images to process (0 = all).")
    parser.add_argument("--workers", type=int, default=4, help="Worker thread pool size.")
    parser.add_argument(
        "--group",
        default="all",
        help="Comma-separated groups: all,companions,realms,stickers,props,silly,books",
    )
    parser.add_argument("--only", default=None, help="Substring filter on relative path.")
    args = parser.parse_args()

    groups = args.group.split(",")
    specs = collect_specs(groups, only=args.only)
    if args.limit > 0:
        specs = specs[: args.limit]

    if not specs:
        print("No matching art specs found (hint: books require backend/curriculum.py).")
        return 0

    client = create_client()
    print(f"Processing {len(specs)} art assets with {args.workers} workers...")

    failures: list[tuple[str, str]] = []
    counts = {"generated": 0, "cached": 0}
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(generate_one, client, spec, args.force): spec for spec in specs}
        for fut in as_completed(futs):
            spec = futs[fut]
            try:
                rel, status = fut.result()
                counts[status] += 1
                print(f"[{status}] {rel}")
            except Exception as exc:  # noqa: BLE001
                failures.append((spec.rel_path, str(exc)))
                print(f"[FAILED] {spec.rel_path}: {exc}", file=sys.stderr)

    print(
        f"Art summary: generated={counts['generated']} cached={counts['cached']} failed={len(failures)}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
