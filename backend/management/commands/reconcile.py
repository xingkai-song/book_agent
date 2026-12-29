from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from backend.billing.models import Usage
from backend.application.execution import finish_uncertain
from backend.conversation.models import Turn


class Command(BaseCommand):
    help = "核实供应商账单后按调用编号结算，确定未计费时填 0。不会重发原问题。"

    def add_arguments(self, parser):
        parser.add_argument("call_id")
        parser.add_argument("--tokens", required=True, type=int)

    @transaction.atomic
    def handle(self, call_id, tokens, **options):
        turn_id = Usage.objects.values_list("turn_id", flat=True).get(pk=call_id)
        turn = Turn.objects.select_for_update().get(pk=turn_id) if turn_id else None
        call = Usage.objects.select_for_update().get(pk=call_id)
        if call.state not in ("uncertain", "unreported") or not 0 <= tokens < 2**40:
            raise CommandError("仅可核销待核实记录，Token 必须是非负整数。")
        call.tokens, call.state = tokens, "reconciled"
        call.debit = tokens if call.source == "platform" else 0
        call.save()
        if turn:
            finish_uncertain(turn)
        self.stdout.write(f"{call.id} 已核实 {tokens} Token")
