package app.musichub.mobile

import org.junit.Assert.assertEquals
import org.junit.Test

class OutboxPolicyTest {
    @Test fun transientResponsesUseBackoff() {
        for(status in listOf(408,425,429,500,503))
            assertEquals(OutboxAction.RETRY,outboxAction(status,"",false))
    }

    @Test fun authFailureStopsWithoutDiscardingWork() {
        assertEquals(OutboxAction.REAUTHORIZE,outboxAction(401,"unauthorized",false))
        assertEquals(OutboxAction.REAUTHORIZE,outboxAction(403,"access_denied",true))
        assertEquals(OutboxAction.REAUTHORIZE,outboxAction(307,"",false))
    }

    @Test fun invalidRowsAndDisabledHistoryAreSkipped() {
        assertEquals(OutboxAction.REJECT,outboxAction(400,"bad_request",false))
        assertEquals(OutboxAction.REJECT,outboxAction(404,"not_found",false))
        assertEquals(OutboxAction.REJECT,outboxAction(403,"forbidden",true))
        assertEquals(OutboxAction.REAUTHORIZE,outboxAction(403,"",true))
    }
}
