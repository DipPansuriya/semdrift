package org.semdrift.orders

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotEquals
import org.junit.jupiter.api.Assertions.assertTrue
import java.time.Instant
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get

@SpringBootTest
@AutoConfigureMockMvc
class OrderControllerTest {
    @Autowired
    lateinit var mvc: MockMvc

    @Test
    fun `seeded order is deterministic and contains correlated risk`() {
        val first = mvc.get("/orders/1").andExpect {
            status { isOk() }
            jsonPath("$.status") { value("APPROVED") }
        }.andReturn().response.contentAsString
        val repeated = mvc.get("/orders/1").andReturn().response.contentAsString
        assertEquals(first, repeated)
        mvc.get("/orders/2").andExpect {
            status { isOk() }
            jsonPath("$.status") { value("DECLINED") }
        }

        @Test
        fun `each split has variable distributions and valid correlated orders`() {
            val generator = OrderGenerator(20261206)
            for (ids in listOf(1..500, 501..1000)) {
                val orders = ids.map(generator::generate)
                assertEquals(250, orders.count { it.status == "APPROVED" })
                assertTrue(orders.map { it.subtotal }.toSet().size > 100)
                assertTrue(orders.map { it.tax }.toSet().size > 50)
                assertTrue(orders.map { it.latency_ms }.toSet().size > 400)
                assertTrue(orders.map { it.risk_score }.toSet().size > 400)
                assertTrue(orders.map { it.created_at }.toSet().size > 400)
                assertTrue(orders.map { it.updated_at }.toSet().size > 400)
                for (order in orders) {
                    assertEquals(order.total, order.subtotal + order.tax)
                    assertTrue(order.tax > 0)
                    assertTrue(order.latency_ms > 0)
                    assertTrue(order.risk_score in 0.12..0.78)
                    assertEquals(order.status == "APPROVED", order.risk_score < 0.5)
                    val delay = Instant.parse(order.updated_at).epochSecond - Instant.parse(order.created_at).epochSecond
                    assertTrue(delay in 30..89)
                }
            }
            val first = generator.generate(1)
            generator.generate(999)
            assertEquals(first, generator.generate(1))
            assertNotEquals(first, OrderGenerator(20261207).generate(1))
        }
    }

    @Test
    fun `rejects invalid and unknown IDs without fabricating orders`() {
        for (id in listOf("0", "-1", "abc", "01", "99999999999999")) {
            mvc.get("/orders/$id").andExpect {
                status { isBadRequest() }
                jsonPath("$.error") { value("invalid_order_id") }
            }
        }
        mvc.get("/orders/1000").andExpect { status { isOk() } }
        mvc.get("/orders/1001").andExpect {
            status { isNotFound() }
            jsonPath("$.error") { value("unknown_order") }
        }
    }

    @Test
    fun `health endpoint is independent of benchmark traffic`() {
        mvc.get("/health").andExpect {
            status { isOk() }
            jsonPath("$.status") { value("ok") }
        }
    }
}
