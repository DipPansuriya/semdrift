package org.semdrift.orders

import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.runApplication
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.ExceptionHandler
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.RestController
import org.springframework.web.bind.annotation.RestControllerAdvice
import org.springframework.web.server.ResponseStatusException

@SpringBootApplication
class Application

fun main(args: Array<String>) {
    runApplication<Application>(*args)
}

data class Order(
    val subtotal: Int,
    val tax: Int,
    val total: Int,
    val currency: String = "USD",
    val created_at: String,
    val updated_at: String,
    val latency_ms: Double,
    val risk_score: Double,
    val status: String,
    val coupon_code: String? = null,
)

@RestController
class OrderController(private val generator: OrderGenerator) {
    @GetMapping("/health")
    fun health(): Map<String, String> = mapOf("status" to "ok")

    @GetMapping("/orders/{orderId}")
    fun getOrder(@PathVariable orderId: String): Order {
        if (!orderId.matches(Regex("[1-9][0-9]{0,3}"))) {
            throw ResponseStatusException(HttpStatus.BAD_REQUEST, "invalid_order_id")
        }
        val id = orderId.toInt()
        if (id > 1000) {
            throw ResponseStatusException(HttpStatus.NOT_FOUND, "unknown_order")
        }
        return generator.generate(id)
    }
}

@RestControllerAdvice
class RequestErrors {
    @ExceptionHandler(ResponseStatusException::class)
    fun handle(error: ResponseStatusException): ResponseEntity<Map<String, String?>> =
        ResponseEntity.status(error.statusCode).body(mapOf("error" to error.reason))
}
