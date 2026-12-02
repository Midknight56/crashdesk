static void planted_fault(void)
{
    volatile int *address = 0;
    *address = 42;
}

static void call_fault(void)
{
    planted_fault();
}

static void start_fault(void)
{
    call_fault();
}

int main(void)
{
    start_fault();
    return 0;
}
