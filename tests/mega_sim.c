/* Runs the compiled motor sketch in the simavr simulator, so its safety rules can be tested without
 * an Arduino or motors. Commands on stdin: "send <line>", "raw <text>", "run <ms>", "state", "out".
 * Simulated time only passes while bytes are sent and during "run". */
#include <simavr/avr_uart.h>
#include <simavr/sim_avr.h>
#include <simavr/sim_elf.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static avr_t *avr;
static avr_irq_t *rx;
static char out[1 << 16];
static size_t nout;

static void on_byte(struct avr_irq_t *irq, uint32_t v, void *p) {
  (void)irq; (void)p;
  if (nout < sizeof out - 1) out[nout++] = (char)v;
}

static void run(avr_cycle_count_t cycles) {
  avr_cycle_count_t end = avr->cycle + cycles;
  while (avr->cycle < end) {
    int s = avr_run(avr);
    if (s == cpu_Done || s == cpu_Crashed) { puts("CRASHED"); exit(1); }
  }
}

/* Half of 115200 baud: sent faster, the simulator's own queue overflows and bytes go missing. */
static void sendc(char c) { avr_raise_irq(rx, (uint8_t)c); run(2 * 16000000 / 11520); }

/* pin -> its port register and bit, its timer's control register, output-connected bit and compare register */
static const struct { int pin, port, bit, tccr, com, ocr, icr; } P[] = {
  {2, 0x2E, 4, 0x90, 5, 0x9A, 0x96}, {3, 0x2E, 5, 0x90, 3, 0x9C, 0x96}, {5, 0x2E, 3, 0x90, 7, 0x98, 0x96},
  {6, 0x102, 3, 0xA0, 7, 0xA8, 0xA6}, {7, 0x102, 4, 0xA0, 5, 0xAA, 0xA6}, {8, 0x102, 5, 0xA0, 3, 0xAC, 0xA6},
  {11, 0x25, 5, 0x80, 7, 0x88, 0x86}, {12, 0x25, 6, 0x80, 5, 0x8A, 0x86},
};
static int word(int a) { return avr->data[a] | avr->data[a + 1] << 8; }

static void state(void) {
  printf("{\"en22\":%d,\"en30\":%d,\"led\":%d,\"tone_top\":%d", avr->data[0x22] & 1, avr->data[0x28] >> 7 & 1,
         avr->data[0x25] >> 7 & 1, avr->data[0x91] & 0x10 ? word(0x96) : 0);
  for (size_t i = 0; i < sizeof P / sizeof *P; i++) {
    int on = avr->data[P[i].tccr] >> P[i].com & 1;
    printf(",\"%d\":%d", P[i].pin, on ? word(P[i].ocr) : (avr->data[P[i].port] >> P[i].bit & 1) * 255);
  }
  puts("}");
}

int main(int argc, char **argv) {
  FILE *answers = fdopen(dup(1), "w");     /* simavr prints its own messages to stdout: send those to stderr */
  dup2(2, 1);
  elf_firmware_t fw;
  memset(&fw, 0, sizeof fw);
  if (argc != 2 || elf_read_firmware(argv[1], &fw)) return 2;
  avr = avr_make_mcu_by_name("atmega2560");
  if (!avr) return 2;
  avr_init(avr);
  avr->frequency = 16000000;
  avr->log = LOG_ERROR;
  avr_load_firmware(avr, &fw);
  uint32_t flags = 0;
  avr_ioctl(avr, AVR_IOCTL_UART_GET_FLAGS('0'), &flags);
  flags &= ~(AVR_UART_FLAG_STDIO | AVR_UART_FLAG_POLL_SLEEP);
  avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
  rx = avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_INPUT);
  avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_OUTPUT), on_byte, NULL);

  fflush(stdout);
  stdout = answers;
  char line[4096];
  while (fgets(line, sizeof line, stdin)) {
    line[strcspn(line, "\n")] = 0;
    if (!strncmp(line, "send ", 5) || !strncmp(line, "raw ", 4)) {
      int nl = line[0] == 's';
      for (char *c = line + (nl ? 5 : 4); *c; c++) sendc(*c);
      if (nl) sendc('\n');
      run(16000);                                         /* 1 ms to act on it */
    } else if (!strncmp(line, "run ", 4)) run((avr_cycle_count_t)atol(line + 4) * 16000);
    else if (!strcmp(line, "state")) state();
    else if (!strcmp(line, "out")) {
      for (size_t i = 0; i < nout; i++) putchar(out[i] == '\n' ? '|' : out[i] == '\r' ? ' ' : out[i]);
      putchar('\n'); nout = 0;
    }
    fflush(stdout);
  }
  return 0;
}
