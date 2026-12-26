package app.musichub.mobile

internal enum class OutboxAction { RETRY, REAUTHORIZE, REJECT }

internal fun outboxAction(status:Int,code:String,historyEvent:Boolean):OutboxAction = when {
    status==401 || status in 300..399 -> OutboxAction.REAUTHORIZE
    status==403 && !(historyEvent && code=="forbidden") -> OutboxAction.REAUTHORIZE
    status in setOf(408,425,429) || status>=500 -> OutboxAction.RETRY
    else -> OutboxAction.REJECT
}
