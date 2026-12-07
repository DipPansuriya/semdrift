package org.semdrift.orders

import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.time.Instant
import kotlin.math.round
import kotlin.math.roundToInt
import org.springframework.beans.factory.annotation.Value
import org.springframework.stereotype.Component

@Component
class OrderGenerator(@Value("\${SEMDRIFT_SEED:20261206}") private val seed: Long) {
    private fun uniform(id: Int, field: String, draw: Int = 0): Double {
        val input = "semdrift-v1|$seed|$id|$field|$draw".toByteArray(StandardCharsets.UTF_8)
        val digest = MessageDigest.getInstance("SHA-256").digest(input)
        return (ByteBuffer.wrap(digest).long ushr 11).toDouble() / 9007199254740992.0
    }

    private fun average(id: Int, field: String, draws: Int): Double =
        (0 until draws).sumOf { uniform(id, field, it) } / draws

    fun generate(id: Int): Order {
        require(id in 1..1000) { "Order ID must be in 1..1000" }
        val subtotal = (500 + 4500 * average(id, "subtotal", 4)).roundToInt()
        val taxBasisPoints = (500 + 500 * uniform(id, "tax_rate")).roundToInt()
        val tax = (subtotal * taxBasisPoints + 5000) / 10000
        val lowRisk = id % 2 == 1
        val risk = if (lowRisk) {
            0.12 + 0.32 * average(id, "risk", 3)
        } else {
            0.54 + 0.24 * average(id, "risk", 3)
        }
        val created = Instant.parse("2026-01-01T00:00:00Z")
            .plusSeconds((uniform(id, "created_at") * 14 * 86400).toLong())
        val updated = created.plusSeconds(30 + (uniform(id, "update_delay") * 60).toLong())
        return Order(
            subtotal = subtotal,
            tax = tax,
            total = subtotal + tax,
            created_at = created.toString(),
            updated_at = updated.toString(),
            latency_ms = round((40 + 260 * average(id, "latency", 3)) * 1000) / 1000,
            risk_score = round(risk * 1_000_000) / 1_000_000,
            status = if (lowRisk) "APPROVED" else "DECLINED",
        )
    }
}
