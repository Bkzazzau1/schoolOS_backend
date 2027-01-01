from django.apps import AppConfig


class DesignsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.designs"
    label = "designs"

    def ready(self):
        from apps.media import registry as media_registry
        from apps.media.bridges.schoollife import owner_kind_for_sync_entity
        from apps.sync import registry

        from .brand_kit import mark_owner_kind
        from .constants import BRAND_KIT
        from .handlers import HANDLERS

        for handler in HANDLERS:
            registry.register(handler)

        # The print logo belongs to the brand kit: the owner adds it, everyone in the school may see it.
        media_registry.register(owner_kind_for_sync_entity(BRAND_KIT))
        # Signatures and stamps: only the owner and the people the owner named on each.
        media_registry.register(mark_owner_kind())

        # SkulGen Print orders print the issued copies this feature makes.
        from apps.printing.sources import register_designs, register_exam_sheets, register_id_cards

        from . import orders, serials

        register_designs(issue=orders.issue, copy_statuses=orders.copy_statuses, shows_photo=orders.shows_photo)
        # And exam sheets in the school's designs, with booklet numbers from the school's own run.
        register_exam_sheets(pages=orders.sheet_pages, draw=orders.draw_sheets, allocate=orders.allocate_serials,
                             serial_text=serials.text, labels=orders.pack_labels)
        # And plastic ID cards, valid once the order is delivered.
        register_id_cards(plan=orders.id_card_plan, holders=orders.id_card_holders, make=orders.make_id_cards,
                          activate=orders.activate_id_cards, cancel=orders.cancel_id_cards)
