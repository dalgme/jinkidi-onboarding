"""실행 파일의 시작점. 인자 없이 실행하면 창이 뜨고, 인자를 주면 명령으로 동작한다."""
import sys

if __name__ == "__main__":
    if len(sys.argv) > 1:
        from organizer.__main__ import main

        sys.exit(main())
    from organizer.gui import main

    main()
